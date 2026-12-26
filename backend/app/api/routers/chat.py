"""SSE streaming chat endpoint (POST /api/chat) and history endpoint (GET /api/chat/{id})."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.agent.runner import run_genie_sse
from app.api.deps import (
    get_bearer_token,
    get_cart_service,
    get_chat_repo,
    get_confirmation_repo,
    get_confirmation_service,
    get_current_user,
    get_group_repo,
    get_order_service,
    get_restaurant_repo,
    get_weather_service,
)
from app.core.memory import trim_and_log_memory
from app.repositories.chat_repo import ChatRepository
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.group_repo import GroupRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.chat import ChatRequest, ConversationOut, MessageOut
from app.services.cart_service import CartService
from app.services.confirmation_service import ConfirmationService
from app.services.order_service import OrderService
from app.services.weather_service import WeatherService

router = APIRouter(prefix="/api/chat", tags=["chat"])


def _format_sse(event_name: str, data: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("")
async def chat_stream(
    body: ChatRequest,
    user: UserContext = Depends(get_current_user),
    bearer_token: str = Depends(get_bearer_token),
    chat_repo: ChatRepository = Depends(get_chat_repo),
    cart_service: CartService = Depends(get_cart_service),
    order_service: OrderService = Depends(get_order_service),
    confirmation_repo: ConfirmationRepository = Depends(get_confirmation_repo),
    confirmation_service: ConfirmationService = Depends(get_confirmation_service),
    restaurant_repo: RestaurantRepository = Depends(get_restaurant_repo),
    weather_service: WeatherService = Depends(get_weather_service),
    group_repo: GroupRepository = Depends(get_group_repo),
) -> StreamingResponse:
    # Validate ownership & ensure conversation before opening the SSE stream.
    conv_id = await chat_repo.ensure_conversation(
        user_id=user.user_id,
        conversation_id=body.conversation_id,
        title=body.message[:60],
    )

    async def event_generator():
        try:
            async for event_name, payload in run_genie_sse(
                user=user,
                bearer_token=bearer_token,
                message=body.message,
                conversation_id=conv_id,
                chat_repo=chat_repo,
                cart_service=cart_service,
                order_service=order_service,
                confirmation_repo=confirmation_repo,
                confirmation_service=confirmation_service,
                restaurant_repo=restaurant_repo,
                weather_service=weather_service,
                group_repo=group_repo,
            ):
                yield _format_sse(event_name, payload)
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001
            yield _format_sse("error", {"code": "STREAM_ERROR", "message": str(exc)})
        finally:
            trim_and_log_memory("chat")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: str,
    user: UserContext = Depends(get_current_user),
    chat_repo: ChatRepository = Depends(get_chat_repo),
) -> ConversationOut:
    conv, rows = await chat_repo.get_conversation_with_messages(
        conversation_id=conversation_id,
        user_id=user.user_id,
    )
    return ConversationOut(
        conversation_id=str(conv["id"]),
        title=conv["title"],
        messages=[
            MessageOut(
                id=str(r["id"]),
                role=r["role"],
                content=r["content"],
                tool_traces=list(r.get("tool_traces") or []),
                usage_meta=dict(r.get("usage_meta") or {}),
                created_at=r["created_at"],
            )
            for r in rows
        ],
    )
