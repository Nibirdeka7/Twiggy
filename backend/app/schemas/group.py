"""Group order session schemas (shared carts with union-of-allergens guardrail and split receipt)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.cart import CartOut
from app.schemas.order import OrderEventOut, OrderItemOut
from app.schemas.restaurant import DishOut


class GroupParticipantOut(BaseModel):
    id: str
    display_name: str
    diet: str
    allergens: list[str] = Field(default_factory=list)
    joined_at: datetime


class JoinGroupRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=60)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[str] = Field(default_factory=list)


class AddGroupItemRequest(BaseModel):
    participant_name: str = Field(min_length=1, max_length=60)
    restaurant_id: str = Field(min_length=1)
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1, le=50)
    clear_other_restaurant: bool = False


class PatchGroupItemRequest(BaseModel):
    participant_name: str = Field(min_length=1, max_length=60)
    quantity: int = Field(ge=0, le=50)


class PerPersonSplitOut(BaseModel):
    name: str
    subtotal_inr: int
    delivery_share_inr: int
    total_inr: int


class GroupPlacedOrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_name: str
    eta_mins: int
    remaining_eta_mins: int
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    items: list[OrderItemOut] = Field(default_factory=list)
    timeline: list[OrderEventOut] = Field(default_factory=list)
    per_person_split: list[PerPersonSplitOut] = Field(default_factory=list)


class GroupRestaurantSummaryOut(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    eta_mins: int
    matching_safe_dishes_count: int = 0
    min_safe_dish_price: int | None = None
    sample_dishes: list[dict[str, Any]] = Field(default_factory=list)


class GroupSessionHostOut(BaseModel):
    code: str
    share_url: str
    host_name: str
    city: str
    is_active: bool
    expires_at: datetime
    participants: list[GroupParticipantOut] = Field(default_factory=list)
    combined_allergens: list[str] = Field(default_factory=list)
    cart: CartOut
    per_person_split: list[PerPersonSplitOut] = Field(default_factory=list)


class GroupSessionPublicOut(BaseModel):
    code: str
    host_name: str
    city: str
    is_active: bool
    expires_at: datetime
    current_restaurant_id: str | None = None
    current_restaurant_name: str | None = None
    restaurant: GroupRestaurantSummaryOut | None = None
    participants: list[GroupParticipantOut] = Field(default_factory=list)
    combined_allergens: list[str] = Field(default_factory=list)
    cart: CartOut
    per_person_split: list[PerPersonSplitOut] = Field(default_factory=list)
    restaurants: list[GroupRestaurantSummaryOut] = Field(default_factory=list)
    placed_order: GroupPlacedOrderOut | None = None


class GroupMenuOut(BaseModel):
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    combined_allergens: list[str] = Field(default_factory=list)
    safe_dishes: list[DishOut] = Field(default_factory=list)
    blocked_dishes: list[DishOut] = Field(default_factory=list)
    blocked_count: int = 0
