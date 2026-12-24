"""Restaurant and dish schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description_sanitized: str = ""
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    eta_mins: int
    matching_safe_dishes_count: int = 0
    min_safe_dish_price: int | None = None
    sample_dishes: list[dict[str, Any]] = Field(default_factory=list)
    injection_sanitized: bool = False


RestaurantSummaryOut = RestaurantOut


class SearchRestaurantsOut(BaseModel):
    city: str
    count: int
    applied_guardrails: dict[str, object] = Field(default_factory=dict)
    restaurants: list[RestaurantOut] = Field(default_factory=list)
    blocked_by_allergens: list[str] = Field(default_factory=list)
    blocked_by_diet: list[str] = Field(default_factory=list)
    blocked_reason: str | None = None
    unavailable_reason: str | None = None
    available_cuisines_in_city: list[str] = Field(default_factory=list)
    fallback_note: str | None = None
    hint: str | None = None


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] = Field(default_factory=list)
    price: int
    prep_minutes: int
    rating: float
    eta_mins: int | None = None
    blocked_reason: str | None = None


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    safe_dishes: list[DishOut] = Field(default_factory=list)
    blocked_count: int = 0
    fallback_note: str | None = None
