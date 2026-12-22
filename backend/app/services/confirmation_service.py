"""ConfirmationService: canonical SHA-256 cart_hash and 5-minute confirmation tokens."""

from __future__ import annotations

import hashlib
import json
import secrets

from app.core.exceptions import DomainError
from app.guardrails.engine import GuardrailEngine
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.order import HIGH_VALUE_THRESHOLD_INR, OrderPreviewOut
from app.services.cart_service import CartService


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
    ) -> None:
        self._confirmation_repo = confirmation_repo
        self._cart_service = cart_service
        self._restaurant_repo = restaurant_repo
        self._guardrails = guardrails or GuardrailEngine()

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

        for item in cart.items:
            dish_v = self._guardrails.check_dish_allowed(
                user_diet=user.diet,
                user_allergens=user.allergens,
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                dish_veg_type=item.veg_type,
                jain_friendly=item.jain_friendly,
                dish_allergens=item.allergens,
            )
            if dish_v is not None:
                raise DomainError(dish_v.code, dish_v.message, status_code=422, details=dish_v.details)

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
            ttl_seconds=ttl_seconds,
        )

        warning: str | None = None
        if requires_high_value:
            warning = (
                f"Order total ₹{cart.total_inr} exceeds ₹{HIGH_VALUE_THRESHOLD_INR}. "
                "Explicit high-value reconfirmation (confirm_high_value=true) is required to place this order."
            )
        elif cart.over_budget:
            warning = f"Order total ₹{cart.total_inr} exceeds your default budget of ₹{user.default_budget}."

        resolved_address = (delivery_address if delivery_address is not None else user.address).strip()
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
            delivery_address=resolved_address,
            requires_high_value_reconfirm=requires_high_value,
            warning=warning,
        )
