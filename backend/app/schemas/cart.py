"""Cart schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AddCartItemRequest(BaseModel):
    restaurant_id: str = Field(min_length=1)
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=0, le=50)
    mode: Literal["increment", "set"] = "increment"
    clear_other_restaurant: bool = False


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


class CartOut(BaseModel):
    is_empty: bool = True
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartItemOut] = Field(default_factory=list)
    subtotal_inr: int = 0
    delivery_fee_inr: int = 0
    total_inr: int = 0
    user_budget_inr: int = 500
    over_budget: bool = False
    eta_mins: int | None = None
