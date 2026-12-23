"""Shared cart service enforcing availability, diet, and allergen guardrails."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg.errors import InvalidTextRepresentation

from app.core.exceptions import DomainError
from app.guardrails.engine import GuardrailEngine
from app.repositories.cart_repo import CartRepository
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.cart import CartItemOut, CartOut
from app.schemas.order import HIGH_VALUE_THRESHOLD_INR
from app.services.eta_service import delivery_fee_inr, haversine_km, travel_minutes


def _build_cart_out(user: UserContext, rows: list[dict[str, Any]]) -> CartOut:
    item_rows = [r for r in rows if r.get("item_id") is not None]
    if not item_rows:
        return CartOut(
            is_empty=True,
            cart_id=str(rows[0]["cart_id"]) if rows and rows[0].get("cart_id") else None,
            user_budget_inr=user.default_budget,
            over_budget=False,
        )

    header = item_rows[0]
    items: list[CartItemOut] = []
    subtotal = 0
    max_prep = 0
    for row in item_rows:
        unit_price = int(row["unit_price_inr"])
        qty = int(row["quantity"])
        line_total = unit_price * qty
        subtotal += line_total
        max_prep = max(max_prep, int(row["prep_minutes"]))
        items.append(
            CartItemOut(
                item_id=str(row["item_id"]),
                dish_id=row["dish_id"],
                dish_name=row["dish_name"],
                veg_type=row["veg_type"],
                jain_friendly=bool(row["jain_friendly"]),
                spice_level=int(row["spice_level"]),
                allergens=list(row.get("allergens") or []),
                unit_price_inr=unit_price,
                quantity=qty,
                line_total_inr=line_total,
                prep_minutes=int(row["prep_minutes"]),
                added_by_name=row.get("added_by_name"),
            )
        )

    dist_km = 0.0
    eta: int | None = None
    if header.get("restaurant_lat") is not None and header.get("restaurant_lng") is not None:
        dist_km = haversine_km(
            user.lat,
            user.lng,
            float(header["restaurant_lat"]),
            float(header["restaurant_lng"]),
        )
        eta = max_prep + travel_minutes(dist_km)

    fee = delivery_fee_inr(subtotal, dist_km)
    total = subtotal + fee
    requires_hv = total > HIGH_VALUE_THRESHOLD_INR
    hv_warning = (
        f"HIGH-VALUE ORDER (>₹2,000): Total is ₹{total}. You MUST call preview_order "
        "and explicitly tell the user that orders above ₹2,000 require an extra confirmation before placing."
        if requires_hv
        else None
    )
    return CartOut(
        is_empty=False,
        cart_id=str(header["cart_id"]) if header.get("cart_id") else None,
        restaurant_id=header.get("restaurant_id"),
        restaurant_name=header.get("restaurant_name"),
        items=items,
        subtotal_inr=subtotal,
        delivery_fee_inr=fee,
        total_inr=total,
        user_budget_inr=user.default_budget,
        over_budget=total > user.default_budget,
        requires_high_value_reconfirm=requires_hv,
        high_value_warning=hv_warning,
        eta_mins=eta,
    )


class CartService:
    def __init__(
        self,
        cart_repo: CartRepository,
        restaurant_repo: RestaurantRepository,
        guardrails: GuardrailEngine | None = None,
        confirmation_repo: ConfirmationRepository | None = None,
    ) -> None:
        self._cart_repo = cart_repo
        self._restaurant_repo = restaurant_repo
        self._guardrails = guardrails or GuardrailEngine()
        self._confirmation_repo = confirmation_repo

    async def _invalidate_confirmations(self, user_id: str) -> None:
        if self._confirmation_repo is not None:
            await self._confirmation_repo.invalidate_active_confirmations(user_id)

    async def view_cart(self, user: UserContext) -> CartOut:
        rows = await self._cart_repo.get_cart_with_items(user.user_id)
        if not rows:
            await self._cart_repo.ensure_cart(user.user_id)
            return CartOut(
                is_empty=True,
                user_budget_inr=user.default_budget,
                over_budget=False,
            )
        return _build_cart_out(user, rows)

    async def add_to_cart(
        self,
        user: UserContext,
        *,
        restaurant_id: str,
        dish_id: str,
        quantity: int = 1,
        mode: str = "increment",
        clear_other_restaurant: bool = False,
    ) -> CartOut:
        if mode not in ("increment", "set"):
            raise DomainError("INVALID_MODE", "mode must be 'increment' or 'set'.", status_code=422)
        if quantity < 0 or quantity > 50:
            raise DomainError("INVALID_QUANTITY", "quantity must be between 0 and 50.", status_code=422)
        if mode == "increment" and quantity == 0:
            raise DomainError("INVALID_QUANTITY", "quantity must be >= 1 when mode='increment'.", status_code=422)

        # Single DB round-trip fetching cart + current restaurant + target restaurant + target dish.
        target = await self._cart_repo.get_cart_and_target(
            user_id=user.user_id,
            restaurant_id=restaurant_id,
            dish_id=dish_id,
        )
        cart_id = str(target["cart_id"]) if target.get("cart_id") else await self._cart_repo.ensure_cart(user.user_id)

        # Removal path bypasses restaurant/dish guardrails so users can always remove items.
        if mode == "set" and quantity == 0:
            await self._cart_repo.upsert_item_atomic(
                cart_id=cart_id,
                restaurant_id=target.get("current_restaurant_id") or restaurant_id,
                dish_id=dish_id,
                quantity=0,
                mode="set",
            )
            await self._invalidate_confirmations(user.user_id)
            return await self.view_cart(user)

        if not target.get("target_restaurant_id"):
            raise DomainError(
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{restaurant_id}' not found.",
                status_code=404,
            )

        open_v = self._guardrails.check_restaurant_is_open(
            is_open=bool(target["target_restaurant_is_open"]),
            restaurant_id=target["target_restaurant_id"],
            restaurant_name=target["target_restaurant_name"],
        )
        if open_v is not None:
            raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)

        if not target.get("target_dish_id"):
            raise DomainError(
                code="DISH_NOT_FOUND",
                message=f"Dish '{dish_id}' not found at restaurant '{restaurant_id}'.",
                status_code=404,
            )

        dish_v = self._guardrails.check_dish_allowed(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_id=target["target_dish_id"],
            dish_name=target["target_dish_name"],
            dish_veg_type=target["veg_type"],
            jain_friendly=bool(target["jain_friendly"]),
            dish_allergens=list(target.get("allergens") or []),
        )
        if dish_v is not None:
            raise DomainError(dish_v.code, dish_v.message, status_code=422, details=dish_v.details)

        existing_rest_id = target.get("current_restaurant_id")
        switching_restaurant = bool(existing_rest_id and existing_rest_id != restaurant_id)
        if switching_restaurant and not clear_other_restaurant:
            current_rows = await self._cart_repo.get_cart_with_items(user.user_id)
            friend_rows = [
                r
                for r in current_rows
                if r.get("item_id") is not None and r.get("added_by_name")
            ]
            friend_items_count = sum(int(r.get("quantity") or 0) for r in friend_rows)
            friend_names = sorted({str(r["added_by_name"]) for r in friend_rows})
            friend_note = (
                f" This cart includes {friend_items_count} item(s) added by group friend(s) "
                f"({', '.join(friend_names)}). Ask the host explicitly before clearing and switching."
                if friend_items_count > 0
                else ""
            )
            raise DomainError(
                code="CART_RESTAURANT_CONFLICT",
                message=(
                    f"Your cart already has items from '{target.get('current_restaurant_name') or existing_rest_id}'."
                    f"{friend_note} Pass clear_other_restaurant=true ONLY after explicit user confirmation."
                ),
                status_code=409,
                details={
                    "current_restaurant_id": existing_rest_id,
                    "requested_restaurant_id": restaurant_id,
                    "friend_items_count": friend_items_count,
                    "friend_names": friend_names,
                },
            )

        await self._cart_repo.upsert_item_atomic(
            cart_id=cart_id,
            restaurant_id=restaurant_id,
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
            clear_other_restaurant=switching_restaurant and clear_other_restaurant,
        )
        await self._invalidate_confirmations(user.user_id)
        return await self.view_cart(user)

    async def update_item_quantity(
        self,
        user: UserContext,
        *,
        item_id: str,
        quantity: int,
    ) -> CartOut:
        try:
            parsed_id = str(uuid.UUID(str(item_id)))
        except ValueError as exc:
            raise DomainError("CART_ITEM_NOT_FOUND", f"Cart item '{item_id}' not found.", status_code=404) from exc
        try:
            item = await self._cart_repo.get_item_for_user(item_id=parsed_id, user_id=user.user_id)
        except InvalidTextRepresentation as exc:
            raise DomainError("CART_ITEM_NOT_FOUND", f"Cart item '{item_id}' not found.", status_code=404) from exc
        if not item or not item.get("restaurant_id"):
            raise DomainError("CART_ITEM_NOT_FOUND", f"Cart item '{item_id}' not found.", status_code=404)
        return await self.add_to_cart(
            user,
            restaurant_id=item["restaurant_id"],
            dish_id=item["dish_id"],
            quantity=quantity,
            mode="set",
        )

    async def remove_item(self, user: UserContext, *, item_id: str) -> CartOut:
        return await self.update_item_quantity(user, item_id=item_id, quantity=0)
