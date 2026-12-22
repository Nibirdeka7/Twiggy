"""Order preview, placement, listing, tracking, cancellation, and live SSE endpoints."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_confirmation_service, get_current_user, get_order_service
from app.schemas.auth import UserContext
from app.schemas.order import (
    CancelOrderOut,
    CancelOrderRequest,
    OrderListOut,
    OrderOut,
    OrderPreviewOut,
    PlaceOrderRequest,
    PreviewOrderRequest,
    TrackOrderOut,
)
from app.services.confirmation_service import ConfirmationService
from app.services.event_bus import EventBus, get_event_bus
from app.services.order_service import OrderService

router = APIRouter(prefix="/api/orders", tags=["orders"])

TERMINAL_STATUSES = {"DELIVERED", "CANCELLED"}


def _format_sse(event_name: str, data: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"


@router.post("/preview", response_model=OrderPreviewOut)
async def preview_order(
    body: PreviewOrderRequest | None = None,
    user: UserContext = Depends(get_current_user),
    confirmation_service: ConfirmationService = Depends(get_confirmation_service),
) -> OrderPreviewOut:
    return await confirmation_service.preview_order(
        user,
        delivery_address=body.delivery_address if body else None,
    )


@router.post("", response_model=OrderOut, status_code=201)
async def place_order(
    body: PlaceOrderRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: UserContext = Depends(get_current_user),
    order_service: OrderService = Depends(get_order_service),
) -> OrderOut:
    return await order_service.place_order(
        user,
        confirmation_id=body.confirmation_id,
        confirm_high_value=body.confirm_high_value,
        delivery_address=body.delivery_address,
        idempotency_key=idempotency_key,
    )


@router.get("", response_model=OrderListOut)
async def list_orders(
    user: UserContext = Depends(get_current_user),
    order_service: OrderService = Depends(get_order_service),
) -> OrderListOut:
    return await order_service.list_orders(user)


@router.get("/{order_id}", response_model=TrackOrderOut)
async def track_order(
    order_id: str,
    user: UserContext = Depends(get_current_user),
    order_service: OrderService = Depends(get_order_service),
) -> TrackOrderOut:
    return await order_service.track_order(user, order_id)


@router.post("/{order_id}/cancel", response_model=CancelOrderOut)
async def cancel_order(
    order_id: str,
    body: CancelOrderRequest | None = None,
    user: UserContext = Depends(get_current_user),
    order_service: OrderService = Depends(get_order_service),
) -> CancelOrderOut:
    return await order_service.cancel_order(
        user,
        order_id,
        reason=body.reason if body else None,
    )


@router.get("/{order_id}/events")
async def order_events_sse(
    order_id: str,
    request: Request,
    user: UserContext = Depends(get_current_user),
    order_service: OrderService = Depends(get_order_service),
    event_bus: EventBus = Depends(get_event_bus),
) -> StreamingResponse:
    # Enforce strict user ownership before opening the SSE stream.
    snapshot = await order_service.track_order(user, order_id)

    async def event_stream():
        queue = event_bus.subscribe(snapshot.order_id)
        try:
            yield _format_sse(
                "status_update",
                {
                    "order_id": snapshot.order_id,
                    "status": snapshot.status,
                    "remaining_eta_mins": snapshot.remaining_eta_mins,
                    "timeline": [e.model_dump(mode="json") for e in snapshot.timeline],
                },
            )
            if snapshot.status in TERMINAL_STATUSES:
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield _format_sse("status_update", ev)
                    if ev.get("status") in TERMINAL_STATUSES:
                        break
                except asyncio.TimeoutError:
                    yield _format_sse("heartbeat", {"order_id": snapshot.order_id})
        except asyncio.CancelledError:
            return
        finally:
            event_bus.unsubscribe(snapshot.order_id, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
