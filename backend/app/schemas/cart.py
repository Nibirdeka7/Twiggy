"""Cart schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AddCartItemRequest(BaseModel):
    restaurant_id: str = Field(min_length=1)
    dish_id: str = Field(min_length=1)
    quantity: int = Field(
        default=1,
        ge=0,
        le=50,
        description=(
            "Non-negative quantity (0..50). Negative quantities are forbidden. "
            "To reduce quantity (e.g. 2 -> 1), pass quantity=1 with mode='set'. "
            "To remove an item completely, pass quantity=0 with mode='set'."
        ),
    )
    mode: Literal["increment", "set"] = Field(
        default="increment",
        description="'increment' adds quantity to existing count; 'set' sets exact count (0 removes).",
    )
    clear_other_restaurant: bool = False
    expected_dish_name: str | None = Field(
        default=None,
        max_length=160,
        description=(
            "Optional dish name safety check. When provided, must match the actual catalog name "
            "of dish_id or the call is rejected with DISH_NAME_MISMATCH."
        ),
    )


class PatchCartItemRequest(BaseModel):
    quantity: int = Field(
        ge=0,
        le=50,
        description="Exact target quantity (0 removes the item from the cart).",
    )


class CartItemOut(BaseModel):
    item_id: str
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] = Field(default_factory=list)
    unit_price_inr: int
    quantity: int
    line_total_inr: int
    prep_minutes: int
    added_by_name: str | None = None


class CartOut(BaseModel):
    is_empty: bool = True
    cart_id: str | None = None
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartItemOut] = Field(default_factory=list)
    subtotal_inr: int = 0
    delivery_fee_inr: int = 0
    total_inr: int = 0
    user_budget_inr: int = 500
    over_budget: bool = False
    budget_status: str = ""
    requires_high_value_reconfirm: bool = False
    high_value_warning: str | None = None
    eta_mins: int | None = None
