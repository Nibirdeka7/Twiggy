"""ConfirmationService: canonical SHA-256 cart_hash and 5-minute confirmation tokens."""

from __future__ import annotations

import hashlib
import json
import secrets

from typing import Any

from app.core.exceptions import DomainError
from app.guardrails.allergens import normalize_allergens
from app.guardrails.engine import GuardrailEngine
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.group_repo import GroupRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.order import HIGH_VALUE_THRESHOLD_INR, OrderPreviewOut
from app.services.cart_service import CartService, format_budget_status


def resolve_checkout_item_policy(
    *,
    host_diet: str,
    host_allergens: list[str],
    added_by_name: str | None,
    group_ctx: dict[str, Any] | None,
) -> tuple[str, list[str]]:
    """Return (effective_diet, effective_allergens) for a cart item at checkout.

    - Without an active group session: strictly enforce host_diet + host_allergens.
    - With an active group session:
      * Allergens are ALWAYS the normalized union of host + all joined participants.
      * If added_by_name is None: enforce host_diet strictly.
      * If added_by_name matches a real joined participant (case-insensitive):
        enforce that participant's diet (zero spoofing bypass for unmatched names).
    """
    if not group_ctx:
        return host_diet, normalize_allergens(host_allergens or [])

    combined_allergens = normalize_allergens(
        list(host_allergens or []) + list(group_ctx.get("combined_allergens") or [])
    )
    if not added_by_name:
        return host_diet, combined_allergens

    target = added_by_name.strip().lower()
    participants_map = {
        str(k).strip().lower(): str(v)
        for k, v in (group_ctx.get("participants") or {}).items()
    }
    matched_diet = participants_map.get(target)
    if matched_diet is not None:
        return matched_diet, combined_allergens
    return host_diet, combined_allergens


def compute_cart_hash(restaurant_id: str, items: list[tuple[str, int, int]]) -> str:
    """Compute canonical SHA-256 cart hash from (dish_id, quantity, unit_price_inr)."""
    payload = {
        "restaurant_id": restaurant_id,
        "items": sorted([list(item) for item in items]),
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ConfirmationService:
    def __init__(
        self,
        confirmation_repo: ConfirmationRepository,
        cart_service: CartService,
        restaurant_repo: RestaurantRepository,
        guardrails: GuardrailEngine | None = None,
        group_repo: GroupRepository | None = None,
    ) -> None:
        self._confirmation_repo = confirmation_repo
        self._cart_service = cart_service
        self._restaurant_repo = restaurant_repo
        self._guardrails = guardrails or GuardrailEngine()
        self._group_repo = group_repo

    async def create_preview(
        self,
        user: UserContext,
        *,
        delivery_address: str | None = None,
        ttl_seconds: int = 300,
    ) -> OrderPreviewOut:
        return await self.preview_order(
            user,
            delivery_address=delivery_address,
            ttl_seconds=ttl_seconds,
        )

    async def preview_order(
        self,
        user: UserContext,
        *,
        delivery_address: str | None = None,
        ttl_seconds: int = 300,
    ) -> OrderPreviewOut:
        cart = await self._cart_service.view_cart(user)
        if cart.is_empty or not cart.restaurant_id or not cart.items:
            raise DomainError(
                code="CART_EMPTY",
                message="Your cart is empty. Add at least one item before previewing an order.",
                status_code=422,
            )

        restaurant = await self._restaurant_repo.get_restaurant(cart.restaurant_id)
        if not restaurant:
            raise DomainError(
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{cart.restaurant_id}' not found.",
                status_code=404,
            )

        open_v = self._guardrails.check_restaurant_is_open(
            is_open=bool(restaurant["is_open"]),
            restaurant_id=restaurant["id"],
            restaurant_name=restaurant["name"],
        )
        if open_v is not None:
            raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)

        group_ctx: dict[str, Any] | None = None
        if self._group_repo is not None and cart.cart_id:
            group_ctx = await self._group_repo.get_active_group_context_for_cart(
                cart.cart_id,
                host_allergens=user.allergens,
            )

        for item in cart.items:
            eff_diet, eff_allergens = resolve_checkout_item_policy(
                host_diet=user.diet,
                host_allergens=user.allergens,
                added_by_name=item.added_by_name,
                group_ctx=group_ctx,
            )
            dish_v = self._guardrails.check_dish_allowed(
                user_diet=eff_diet,
                user_allergens=eff_allergens,
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                dish_veg_type=item.veg_type,
                jain_friendly=item.jain_friendly,
                dish_allergens=item.allergens,
            )
            if dish_v is not None:
                raise DomainError(dish_v.code, dish_v.message, status_code=422, details=dish_v.details)

        effective_address = (delivery_address or "").strip() or (user.address or "").strip()
        if not effective_address:
            raise DomainError(
                code="MISSING_DELIVERY_ADDRESS",
                message="Please set a delivery address in your profile or pass delivery_address to preview_order.",
                status_code=400,
            )

        cart_hash = compute_cart_hash(
            cart.restaurant_id,
            [(i.dish_id, i.quantity, i.unit_price_inr) for i in cart.items],
        )
        requires_high_value = cart.total_inr > HIGH_VALUE_THRESHOLD_INR
        confirmation_id = f"conf_{secrets.token_hex(24)}"

        row = await self._confirmation_repo.create_confirmation(
            confirmation_id=confirmation_id,
            user_id=user.user_id,
            restaurant_id=cart.restaurant_id,
            cart_hash=cart_hash,
            subtotal_inr=cart.subtotal_inr,
            delivery_fee_inr=cart.delivery_fee_inr,
            total_inr=cart.total_inr,
            eta_mins=cart.eta_mins or 20,
            requires_high_value_reconfirm=requires_high_value,
            delivery_address=effective_address,
            ttl_seconds=ttl_seconds,
        )

        warning: str | None = None
        if requires_high_value and cart.over_budget:
            warning = (
                f"Total ₹{cart.total_inr} exceeds your ₹{user.default_budget} budget and "
                "the ₹2,000 high-value threshold. Please confirm to place this order."
            )
        elif requires_high_value:
            warning = (
                f"Total ₹{cart.total_inr} exceeds the ₹2,000 high-value threshold. "
                "Please confirm to place this order."
            )
        elif cart.over_budget:
            warning = f"Order total ₹{cart.total_inr} exceeds your default budget of ₹{user.default_budget}."

        return OrderPreviewOut(
            confirmation_id=row["id"],
            expires_at=row["expires_at"],
            cart_hash=cart_hash,
            restaurant_id=cart.restaurant_id,
            restaurant_name=cart.restaurant_name or restaurant["name"],
            items=cart.items,
            subtotal_inr=cart.subtotal_inr,
            delivery_fee_inr=cart.delivery_fee_inr,
            total_inr=cart.total_inr,
            eta_mins=cart.eta_mins or 20,
            user_budget_inr=user.default_budget,
            over_budget=cart.over_budget,
            budget_status=format_budget_status(cart.total_inr, user.default_budget),
            delivery_address=row.get("delivery_address") or effective_address,
            requires_high_value_reconfirm=requires_high_value,
            warning=warning,
        )
