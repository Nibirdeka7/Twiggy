"""OrderService: atomic place_order, list/track_order, and cancel_order."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg.errors import InvalidTextRepresentation

from app.core.exceptions import DomainError
from app.guardrails.engine import GuardrailEngine
from app.repositories.order_repo import OrderRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.order import (
    HIGH_VALUE_THRESHOLD_INR,
    CancelOrderOut,
    OrderEventOut,
    OrderItemOut,
    OrderListOut,
    OrderOut,
    TrackOrderOut,
)
from app.services.confirmation_service import compute_cart_hash, resolve_checkout_item_policy
from app.services.event_bus import EventBus, get_event_bus


def _parse_order_uuid(order_id: str) -> str:
    try:
        return str(uuid.UUID(str(order_id)))
    except ValueError as exc:
        raise DomainError(
            code="ORDER_NOT_FOUND",
            message=f"Order '{order_id}' was not found.",
            status_code=404,
        ) from exc


def _to_order_items(rows: list[dict[str, Any]]) -> list[OrderItemOut]:
    return [
        OrderItemOut(
            dish_id=r["dish_id"],
            dish_name=r["dish_name"],
            unit_price_inr=int(r["unit_price_inr"]),
            quantity=int(r["quantity"]),
            line_total_inr=int(r["unit_price_inr"]) * int(r["quantity"]),
            added_by_name=r.get("added_by_name"),
        )
        for r in rows
    ]


def _to_order_out(row: dict[str, Any], item_rows: list[dict[str, Any]]) -> OrderOut:
    return OrderOut(
        order_id=str(row["id"]),
        status=row["status"],
        restaurant_id=row["restaurant_id"],
        restaurant_name=row["restaurant_name"],
        items=_to_order_items(item_rows),
        subtotal_inr=int(row["subtotal_inr"]),
        delivery_fee_inr=int(row["delivery_fee_inr"]),
        total_inr=int(row["total_inr"]),
        eta_mins=int(row["eta_mins"]),
        delivery_address=row.get("delivery_address") or "",
        placed_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _remaining_eta_mins(status: str, eta_mins: int, created_at: Any, db_now: Any) -> int:
    if status in ("DELIVERED", "CANCELLED"):
        return 0
    elapsed_mins = max(0, int((db_now - created_at).total_seconds() // 60))
    return max(1, eta_mins - elapsed_mins)


class OrderService:
    def __init__(
        self,
        order_repo: OrderRepository,
        guardrails: GuardrailEngine | None = None,
        event_bus: EventBus | None = None,
        restaurant_repo: RestaurantRepository | None = None,
    ) -> None:
        self._order_repo = order_repo
        self._guardrails = guardrails or GuardrailEngine()
        self._event_bus = event_bus or get_event_bus()
        self._restaurant_repo = restaurant_repo

    async def place_order(
        self,
        user: UserContext,
        *,
        confirmation_id: str,
        confirm_high_value: bool = False,
        delivery_address: str | None = None,
        idempotency_key: str | None = None,
    ) -> OrderOut:
        explicit_address = (delivery_address or "").strip() or None
        fallback_address = (user.address or "").strip()

        def _validate(
            conf: dict[str, Any],
            cart_items: list[dict[str, Any]],
            restaurant: dict[str, Any],
            group_ctx: dict[str, Any] | None = None,
        ) -> None:
            open_v = self._guardrails.check_restaurant_is_open(
                is_open=bool(restaurant["is_open"]),
                restaurant_id=restaurant["id"],
                restaurant_name=restaurant["name"],
            )
            if open_v is not None:
                raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)

            for item in cart_items:
                eff_diet, eff_allergens = resolve_checkout_item_policy(
                    host_diet=user.diet,
                    host_allergens=user.allergens,
                    added_by_name=item.get("added_by_name"),
                    group_ctx=group_ctx,
                )
                dish_v = self._guardrails.check_dish_allowed(
                    user_diet=eff_diet,
                    user_allergens=eff_allergens,
                    dish_id=item["dish_id"],
                    dish_name=item["dish_name"],
                    dish_veg_type=item["veg_type"],
                    jain_friendly=bool(item["jain_friendly"]),
                    dish_allergens=list(item.get("allergens") or []),
                )
                if dish_v is not None:
                    raise DomainError(dish_v.code, dish_v.message, status_code=422, details=dish_v.details)

            live_hash = compute_cart_hash(
                conf["restaurant_id"],
                [(i["dish_id"], int(i["quantity"]), int(i["unit_price_inr"])) for i in cart_items],
            )
            if live_hash != conf["cart_hash"]:
                raise DomainError(
                    code="CONFIRMATION_STALE_CART",
                    message="Your cart changed since preview_order. Please call preview_order again.",
                    status_code=409,
                )

            if int(conf["total_inr"]) > HIGH_VALUE_THRESHOLD_INR and not confirm_high_value:
                raise DomainError(
                    code="HIGH_VALUE_RECONFIRM_REQUIRED",
                    message=(
                        f"Order total ₹{int(conf['total_inr'])} exceeds ₹{HIGH_VALUE_THRESHOLD_INR}. "
                        "Call place_order with confirm_high_value=true after explicit user confirmation."
                    ),
                    status_code=422,
                    details={"total_inr": int(conf["total_inr"]), "threshold_inr": HIGH_VALUE_THRESHOLD_INR},
                )

        order_row, item_rows, was_replay = await self._order_repo.place_order_tx(
            user_id=user.user_id,
            confirmation_id=confirmation_id,
            confirm_high_value=confirm_high_value,
            delivery_address=explicit_address,
            fallback_address=fallback_address,
            idempotency_key=idempotency_key.strip() if idempotency_key else None,
            validate_callback=_validate,
            cached_restaurant_lookup=(
                self._restaurant_repo.get_restaurant
                if self._restaurant_repo is not None
                else None
            ),
        )
        order_out = _to_order_out(order_row, item_rows)
        if not was_replay:
            self._event_bus.wake_simulator()
            await self._event_bus.publish(
                order_out.order_id,
                {
                    "order_id": order_out.order_id,
                    "status": order_out.status,
                    "note": "Order placed and sent to restaurant.",
                    "timestamp": order_out.placed_at.isoformat(),
                    "remaining_eta_mins": order_out.eta_mins,
                },
            )
        return order_out

    async def list_orders(self, user: UserContext) -> OrderListOut:
        orders, items_by_order = await self._order_repo.list_orders(user.user_id)
        out = [_to_order_out(o, items_by_order.get(str(o["id"]), [])) for o in orders]
        return OrderListOut(items=out, total=len(out))

    async def track_order(self, user: UserContext, order_id: str) -> TrackOrderOut:
        parsed_id = _parse_order_uuid(order_id)
        try:
            order, item_rows, event_rows = await self._order_repo.get_order_with_events(
                parsed_id, user.user_id
            )
        except InvalidTextRepresentation as exc:
            raise DomainError(
                code="ORDER_NOT_FOUND",
                message=f"Order '{order_id}' was not found.",
                status_code=404,
            ) from exc
        if not order:
            raise DomainError(
                code="ORDER_NOT_FOUND",
                message=f"Order '{order_id}' was not found.",
                status_code=404,
            )

        timeline = [
            OrderEventOut(
                status=e["status"],
                note=e.get("note") or "",
                timestamp=e["created_at"],
            )
            for e in event_rows
        ]
        return TrackOrderOut(
            order_id=str(order["id"]),
            status=order["status"],
            restaurant_id=order["restaurant_id"],
            restaurant_name=order["restaurant_name"],
            items=_to_order_items(item_rows),
            subtotal_inr=int(order["subtotal_inr"]),
            delivery_fee_inr=int(order["delivery_fee_inr"]),
            total_inr=int(order["total_inr"]),
            eta_mins=int(order["eta_mins"]),
            remaining_eta_mins=_remaining_eta_mins(
                order["status"], int(order["eta_mins"]), order["created_at"], order["db_now"]
            ),
            delivery_address=order.get("delivery_address") or "",
            placed_at=order["created_at"],
            updated_at=order["updated_at"],
            timeline=timeline,
        )

    async def cancel_order(
        self,
        user: UserContext,
        order_id: str,
        *,
        reason: str | None = None,
    ) -> CancelOrderOut:
        parsed_id = _parse_order_uuid(order_id)
        result = await self._order_repo.cancel_order_tx(
            order_id=parsed_id,
            user_id=user.user_id,
            reason=reason,
        )
        await self._event_bus.publish(
            result["order_id"],
            {
                "order_id": result["order_id"],
                "status": "CANCELLED",
                "note": result["note"],
                "timestamp": result["event_timestamp"].isoformat(),
                "remaining_eta_mins": 0,
            },
        )
        return CancelOrderOut(
            order_id=result["order_id"],
            status=result["status"],
            restaurant_name=result["restaurant_name"],
            cancelled_at=result["cancelled_at"],
            note=result["note"],
        )
