"""Shared cart service enforcing availability, diet, and allergen guardrails."""

from __future__ import annotations

from app.core.exceptions import DomainError
from app.guardrails.engine import GuardrailEngine
from app.repositories.cart_repo import CartRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.cart import CartItemOut, CartOut
from app.services.eta_service import delivery_fee_inr, haversine_km, travel_minutes


class CartService:
    def __init__(
        self,
        cart_repo: CartRepository,
        restaurant_repo: RestaurantRepository,
        guardrails: GuardrailEngine | None = None,
    ) -> None:
        self._cart_repo = cart_repo
        self._restaurant_repo = restaurant_repo
        self._guardrails = guardrails or GuardrailEngine()

    async def view_cart(self, user: UserContext) -> CartOut:
        cart = await self._cart_repo.get_or_create_cart(user.user_id)
        rows = await self._cart_repo.get_cart_items(str(cart["id"]))
        if not rows:
            return CartOut(
                is_empty=True,
                user_budget_inr=user.default_budget,
                over_budget=False,
            )

        items: list[CartItemOut] = []
        subtotal = 0
        max_prep = 0
        for row in rows:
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
                )
            )

        dist_km = 0.0
        eta: int | None = None
        if cart.get("restaurant_lat") is not None and cart.get("restaurant_lng") is not None:
            dist_km = haversine_km(
                user.lat,
                user.lng,
                float(cart["restaurant_lat"]),
                float(cart["restaurant_lng"]),
            )
            eta = max_prep + travel_minutes(dist_km)

        fee = delivery_fee_inr(subtotal, dist_km)
        total = subtotal + fee
        return CartOut(
            is_empty=False,
            restaurant_id=cart.get("restaurant_id"),
            restaurant_name=cart.get("restaurant_name"),
            items=items,
            subtotal_inr=subtotal,
            delivery_fee_inr=fee,
            total_inr=total,
            user_budget_inr=user.default_budget,
            over_budget=total > user.default_budget,
            eta_mins=eta,
        )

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

        cart = await self._cart_repo.get_or_create_cart(user.user_id)
        cart_id = str(cart["id"])

        # Removal path bypasses restaurant/dish guardrails so users can always remove items.
        if mode == "set" and quantity == 0:
            await self._cart_repo.upsert_item(
                cart_id=cart_id,
                restaurant_id=cart.get("restaurant_id") or restaurant_id,
                dish_id=dish_id,
                quantity=0,
                mode="set",
            )
            return await self.view_cart(user)

        restaurant = await self._restaurant_repo.get_restaurant(restaurant_id)
        if not restaurant:
            raise DomainError(
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{restaurant_id}' not found.",
                status_code=404,
            )

        open_v = self._guardrails.check_restaurant_is_open(
            is_open=bool(restaurant["is_open"]),
            restaurant_id=restaurant["id"],
            restaurant_name=restaurant["name"],
        )
        if open_v is not None:
            raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)

        dish = await self._restaurant_repo.get_dish(dish_id)
        if not dish or dish["restaurant_id"] != restaurant_id:
            raise DomainError(
                code="DISH_NOT_FOUND",
                message=f"Dish '{dish_id}' not found at restaurant '{restaurant_id}'.",
                status_code=404,
            )

        dish_v = self._guardrails.check_dish_allowed(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_id=dish["id"],
            dish_name=dish["name"],
            dish_veg_type=dish["veg_type"],
            jain_friendly=bool(dish["jain_friendly"]),
            dish_allergens=list(dish.get("allergens") or []),
        )
        if dish_v is not None:
            raise DomainError(dish_v.code, dish_v.message, status_code=422, details=dish_v.details)

        existing_rest_id = cart.get("restaurant_id")
        if existing_rest_id and existing_rest_id != restaurant_id:
            if not clear_other_restaurant:
                raise DomainError(
                    code="CART_RESTAURANT_CONFLICT",
                    message=(
                        f"Your cart already has items from '{cart.get('restaurant_name') or existing_rest_id}'. "
                        "Pass clear_other_restaurant=true to switch restaurants."
                    ),
                    status_code=409,
                    details={
                        "current_restaurant_id": existing_rest_id,
                        "requested_restaurant_id": restaurant_id,
                    },
                )
            await self._cart_repo.clear_cart_and_set_restaurant(cart_id, restaurant_id)

        await self._cart_repo.upsert_item(
            cart_id=cart_id,
            restaurant_id=restaurant_id,
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
        )
        return await self.view_cart(user)
