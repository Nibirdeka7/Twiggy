"""Order confirmation, order lifecycle, tracking, and cancellation schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.cart import CartItemOut

HIGH_VALUE_THRESHOLD_INR = 2000


class PreviewOrderRequest(BaseModel):
    delivery_address: str | None = Field(default=None, max_length=300)


OrderPreviewItemOut = CartItemOut


class OrderPreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart_hash: str
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemOut] = Field(default_factory=list)
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    eta_mins: int
    user_budget_inr: int
    over_budget: bool
    budget_status: str = ""
    delivery_address: str = ""
    requires_high_value_reconfirm: bool = False
    warning: str | None = None


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    confirm_high_value: bool = False
    delivery_address: str | None = Field(default=None, max_length=300)


class OrderItemOut(BaseModel):
    dish_id: str
    dish_name: str
    unit_price_inr: int
    quantity: int
    line_total_inr: int
    added_by_name: str | None = None


class OrderEventOut(BaseModel):
    status: str
    note: str = ""
    timestamp: datetime


class OrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemOut] = Field(default_factory=list)
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    eta_mins: int
    delivery_address: str = ""
    placed_at: datetime
    updated_at: datetime


class OrderListOut(BaseModel):
    items: list[OrderOut] = Field(default_factory=list)
    total: int = 0


class TrackOrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemOut] = Field(default_factory=list)
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    eta_mins: int
    remaining_eta_mins: int
    delivery_address: str = ""
    placed_at: datetime
    updated_at: datetime
    timeline: list[OrderEventOut] = Field(default_factory=list)


class CancelOrderRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class CancelOrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_name: str
    cancelled_at: datetime
    note: str = ""
