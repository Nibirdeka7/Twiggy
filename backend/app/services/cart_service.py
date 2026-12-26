"""Shared cart service enforcing availability, diet, and allergen guardrails."""

from __future__ import annotations

import re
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


def format_budget_status(total_inr: int, budget_inr: int) -> str:
    if total_inr <= budget_inr:
        return (
            f"WITHIN_BUDGET: Total ₹{total_inr} is under your ₹{budget_inr} budget "
            "(do NOT warn that it exceeds budget)."
        )
    return (
        f"OVER_BUDGET: Total ₹{total_inr} exceeds your ₹{budget_inr} budget "
        f"by ₹{total_inr - budget_inr}."
    )


def format_high_value_cart_warning(total_inr: int) -> str:
    return (
        f"Total ₹{total_inr} exceeds the ₹2,000 high-value threshold; "
        "call preview_order now so the user can review and confirm."
    )

_NAME_STOPWORDS = frozenset({"the", "a", "an", "of", "with", "and", "in"})
_VARIANT_WORDS = frozenset(
    {"regular", "special", "combo", "deluxe", "mini", "large", "small", "half", "full", "family", "jumbo"}
)


def _name_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", text.lower())
        if tok not in _NAME_STOPWORDS
    }


def _dish_names_match(expected: str, actual: str) -> bool:
    """Return True if expected_dish_name reasonably matches the catalog dish name."""
    exp_clean = re.sub(r"\s+", " ", expected.strip().lower())
    act_clean = re.sub(r"\s+", " ", actual.strip().lower())
    if not exp_clean or not act_clean:
        return True
    if exp_clean == act_clean:
        return True

    exp_tokens = _name_tokens(exp_clean)
    act_tokens = _name_tokens(act_clean)
    exp_var = exp_tokens & _VARIANT_WORDS
    act_var = act_tokens & _VARIANT_WORDS
    exp_core = exp_tokens - _VARIANT_WORDS
    act_core = act_tokens - _VARIANT_WORDS

    if exp_core and act_core:
        overlap = len(exp_core & act_core)
        if overlap == 0:
            return False
        if (overlap / len(exp_core)) < 0.6:
            return False
    elif exp_clean not in act_clean and act_clean not in exp_clean:
        return False

    if exp_var and act_var and exp_var.isdisjoint(act_var):
        return False
    return True


def _build_cart_out(user: UserContext, rows: list[dict[str, Any]]) -> CartOut:
    item_rows = [r for r in rows if r.get("item_id") is not None]
    if not item_rows:
        return CartOut(
            is_empty=True,
            cart_id=str(rows[0]["cart_id"]) if rows and rows[0].get("cart_id") else None,
            user_budget_inr=user.default_budget,
            over_budget=False,
            budget_status=format_budget_status(0, user.default_budget),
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
    hv_warning = format_high_value_cart_warning(total) if requires_hv else None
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
        budget_status=format_budget_status(total, user.default_budget),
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
                budget_status=format_budget_status(0, user.default_budget),
            )
        return _build_cart_out(user, rows)

    async def _find_matching_safe_dishes(
        self,
        user: UserContext,
        *,
        restaurant_id: str,
        expected_dish_name: str,
    ) -> list[dict[str, Any]]:
        if not hasattr(self._restaurant_repo, "get_menu_dishes"):
            return []
        core = sorted(_name_tokens(expected_dish_name) - _VARIANT_WORDS)
        raw_dishes = await self._restaurant_repo.get_menu_dishes(restaurant_id=restaurant_id)
        matches: list[dict[str, Any]] = []
        for d in raw_dishes:
            if (
                self._guardrails.check_dish_allowed(
                    user_diet=user.diet,
                    user_allergens=user.allergens,
                    dish_id=d["id"],
                    dish_name=d["name"],
                    dish_veg_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    dish_allergens=list(d.get("allergens") or []),
                )
                is not None
            ):
                continue
            d_tokens = _name_tokens(d["name"])
            if core and not (set(core) & d_tokens):
                continue
            matches.append(
                {
                    "dish_id": d["id"],
                    "name": d["name"],
                    "price": int(d["price"]),
                }
            )
            if len(matches) >= 6:
                break
        return matches

    async def add_to_cart(
        self,
        user: UserContext,
        *,
        restaurant_id: str,
        dish_id: str,
        quantity: int = 1,
        mode: str = "increment",
        clear_other_restaurant: bool = False,
        expected_dish_name: str | None = None,
    ) -> CartOut:
        if mode not in ("increment", "set"):
            raise DomainError("INVALID_MODE", "mode must be 'increment' or 'set'.", status_code=422)
        if quantity < 0 or quantity > 50:
            raise DomainError("INVALID_QUANTITY", "quantity must be between 0 and 50.", status_code=422)
        if mode == "increment" and quantity == 0:
            raise DomainError("INVALID_QUANTITY", "quantity must be >= 1 when mode='increment'.", status_code=422)

        # Pre-validate restaurant, availability, dish, guardrails, and expected_dish_name from warm catalog cache
        # before querying Neon PG (skipping DB writes/reads completely on invalid or mismatched calls).
        cached_target: dict[str, Any] | None = None
        if not (mode == "set" and quantity == 0) and hasattr(self._restaurant_repo, "get_dish_with_restaurant"):
            cached_target = await self._restaurant_repo.get_dish_with_restaurant(restaurant_id, dish_id)
            if cached_target is None:
                raise DomainError(
                    code="RESTAURANT_NOT_FOUND",
                    message=f"Restaurant '{restaurant_id}' not found.",
                    status_code=404,
                )
            open_v = self._guardrails.check_restaurant_is_open(
                is_open=bool(cached_target["restaurant_is_open"]),
                restaurant_id=cached_target["restaurant_id"],
                restaurant_name=cached_target["restaurant_name"],
            )
            if open_v is not None:
                raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)
            if not cached_target.get("dish_id"):
                raise DomainError(
                    code="DISH_NOT_FOUND",
                    message=f"Dish '{dish_id}' not found at restaurant '{restaurant_id}'.",
                    status_code=404,
                )
            if expected_dish_name and not _dish_names_match(expected_dish_name, cached_target["dish_name"]):
                matches = await self._find_matching_safe_dishes(
                    user,
                    restaurant_id=restaurant_id,
                    expected_dish_name=expected_dish_name,
                )
                match_hint = (
                    " Matching safe dishes at this restaurant: "
                    + ", ".join(f"{m['dish_id']} ({m['name']} - ₹{m['price']})" for m in matches)
                    if matches
                    else f" Call get_menu(restaurant_id='{restaurant_id}', query='{expected_dish_name}') to find the exact dish_id."
                )
                raise DomainError(
                    code="DISH_NAME_MISMATCH",
                    message=(
                        f"Dish ID '{dish_id}' is '{cached_target['dish_name']}' (₹{cached_target['price']}), "
                        f"not '{expected_dish_name}'.{match_hint}"
                    ),
                    status_code=422,
                    details={
                        "restaurant_id": restaurant_id,
                        "dish_id": dish_id,
                        "actual_dish_name": cached_target["dish_name"],
                        "expected_dish_name": expected_dish_name,
                        "matching_dishes": matches,
                    },
                )
            dish_v = self._guardrails.check_dish_allowed(
                user_diet=user.diet,
                user_allergens=user.allergens,
                dish_id=cached_target["dish_id"],
                dish_name=cached_target["dish_name"],
                dish_veg_type=cached_target["veg_type"],
                jain_friendly=bool(cached_target["jain_friendly"]),
                dish_allergens=list(cached_target.get("allergens") or []),
            )
            if dish_v is not None:
                raise DomainError(dish_v.code, dish_v.message, status_code=422, details=dish_v.details)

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

        if cached_target is None:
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

            if expected_dish_name and not _dish_names_match(expected_dish_name, target["target_dish_name"]):
                matches = await self._find_matching_safe_dishes(
                    user,
                    restaurant_id=restaurant_id,
                    expected_dish_name=expected_dish_name,
                )
                match_hint = (
                    " Matching safe dishes at this restaurant: "
                    + ", ".join(f"{m['dish_id']} ({m['name']} - ₹{m['price']})" for m in matches)
                    if matches
                    else ""
                )
                raise DomainError(
                    code="DISH_NAME_MISMATCH",
                    message=(
                        f"Dish ID '{dish_id}' is '{target['target_dish_name']}', "
                        f"not '{expected_dish_name}'.{match_hint}"
                    ),
                    status_code=422,
                    details={
                        "restaurant_id": restaurant_id,
                        "dish_id": dish_id,
                        "actual_dish_name": target["target_dish_name"],
                        "expected_dish_name": expected_dish_name,
                        "matching_dishes": matches,
                    },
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
