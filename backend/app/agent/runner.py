"""Async SSE generator orchestrating Genie v0.3 runs and Neon PG message persistence."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from app.agent.client.mcp_client import open_mcp_session
from app.agent.graph import genie_graph
from app.agent.utils.thinking_filter import strip_thinking_tags
from app.repositories.chat_repo import ChatRepository
from app.schemas.auth import UserContext
from app.services.cart_service import CartService
from app.services.order_service import OrderService

logger = logging.getLogger("twiggy.agent")


def _extract_reply_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts).strip()
    return str(content).strip()


def _summarize_past_orders(orders: list[Any], limit: int = 3) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for o in orders[:limit]:
        summaries.append(
            {
                "order_id": o.order_id,
                "restaurant_id": o.restaurant_id,
                "restaurant_name": o.restaurant_name,
                "status": o.status,
                "total_inr": o.total_inr,
                "items": [
                    {
                        "dish_id": i.dish_id,
                        "dish_name": i.dish_name,
                        "quantity": i.quantity,
                        "unit_price_inr": i.unit_price_inr,
                    }
                    for i in o.items
                ],
            }
        )
    return summaries


async def run_genie_sse(
    *,
    user: UserContext,
    bearer_token: str,
    message: str,
    conversation_id: str | None,
    chat_repo: ChatRepository,
    cart_service: CartService,
    order_service: OrderService,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Yield (event_name, payload) tuples for POST /api/chat SSE streaming."""
    conv_id = await chat_repo.ensure_conversation(
        user_id=user.user_id,
        conversation_id=conversation_id,
        title=message[:60],
    )
    yield ("session", {"conversation_id": conv_id})

    await chat_repo.append_message(
        conversation_id=conv_id,
        role="user",
        content=message,
    )

    initial_cart, order_list = await asyncio.gather(
        cart_service.view_cart(user),
        order_service.list_orders(user),
    )
    past_orders_summary = _summarize_past_orders(order_list.items, limit=3)

    event_queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def sse_emit(event_name: str, payload: dict[str, Any]) -> None:
        event_queue.put_nowait((event_name, payload))

    final_state: dict[str, Any] = {}
    run_error: Exception | None = None

    async def _execute_graph() -> None:
        nonlocal final_state, run_error
        try:
            async with open_mcp_session(bearer_token) as mcp_session:
                mcp_tools = await mcp_session.list_tools()
                config = {
                    "configurable": {
                        "thread_id": conv_id,
                        "bearer_token": bearer_token,
                        "mcp_session": mcp_session,
                        "sse_emit": sse_emit,
                        "user_profile": user.model_dump(),
                        "cart_snapshot": initial_cart.model_dump(),
                        "past_orders_summary": past_orders_summary,
                        "mcp_tools": mcp_tools,
                    }
                }
                final_state = await genie_graph.ainvoke(
                    {"messages": [HumanMessage(content=message)]},
                    config=config,
                )
        except Exception as exc:  # noqa: BLE001
            run_error = exc
        finally:
            event_queue.put_nowait(None)

    task = asyncio.create_task(_execute_graph())
    emitted_tokens = False
    while True:
        item = await event_queue.get()
        if item is None:
            break
        ev_name, ev_payload = item
        if ev_name == "token" and ev_payload.get("delta"):
            emitted_tokens = True
        yield (ev_name, ev_payload)
    await task

    if run_error is not None:
        logger.warning("Genie run error for conv=%s: %s", conv_id, run_error)
        yield (
            "error",
            {
                "code": "AGENT_ERROR",
                "message": f"Genie failed to respond: {run_error}",
            },
        )
        return

    reply = ""
    for msg in reversed(final_state.get("messages") or []):
        if isinstance(msg, AIMessage):
            text = strip_thinking_tags(_extract_reply_text(msg.content))
            if text:
                reply = text
                break
    if not reply:
        reply = "I hit the tool step limit before finishing. Please try refining your request."
    if not emitted_tokens and reply:
        yield ("token", {"delta": reply})

    traces = list(final_state.get("turn_tool_traces") or [])
    usage = dict(final_state.get("turn_usage") or {})
    usage["injections_sanitized"] = int(final_state.get("turn_injections_sanitized") or 0)

    await chat_repo.append_message(
        conversation_id=conv_id,
        role="assistant",
        content=reply,
        tool_traces=traces,
        usage_meta=usage,
    )
    yield ("done", {"conversation_id": conv_id, "usage": usage})
