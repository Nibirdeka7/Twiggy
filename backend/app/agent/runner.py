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
from app.repositories.group_repo import GroupRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.services.cart_service import CartService
from app.services.order_service import OrderService
from app.services.weather_service import WeatherService

logger = logging.getLogger("twiggy.agent")


def _format_exception_tree(exc: BaseException) -> str:
    """Recursively unpack BaseExceptionGroup / ExceptionGroup so root errors are never hidden."""
    if hasattr(exc, "exceptions") and isinstance(exc.exceptions, (tuple, list)):
        sub = "; ".join(_format_exception_tree(e) for e in exc.exceptions)
        return f"{type(exc).__name__}({sub})"
    cause = f" <- {_format_exception_tree(exc.__cause__)}" if exc.__cause__ else ""
    return f"{type(exc).__name__}: {exc}{cause}"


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
    restaurant_repo: RestaurantRepository | None = None,
    weather_service: WeatherService | None = None,
    group_repo: GroupRepository | None = None,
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

    async def _safe_weather() -> dict[str, Any] | None:
        if weather_service is None:
            return None
        try:
            cuisines = (
                await restaurant_repo.get_open_cuisines_in_city(user.city)
                if restaurant_repo is not None
                else []
            )
            return await weather_service.get_context(user, available_cuisines=cuisines)
        except Exception as exc:  # noqa: BLE001
            logger.info("Skipping weather context for conv=%s: %s", conv_id, exc)
            return None

    try:
        initial_cart, order_list, weather_time_context = await asyncio.gather(
            cart_service.view_cart(user),
            order_service.list_orders(user),
            _safe_weather(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Pre-run DB fetch error for conv=%s: %s", conv_id, exc)
        yield ("error", {"code": "CONTEXT_LOAD_ERROR", "message": f"Failed to load user context: {exc}"})
        return
    past_orders_summary = _summarize_past_orders(order_list.items, limit=3)

    active_group_session: dict[str, Any] | None = None
    if group_repo is not None and initial_cart.cart_id:
        try:
            gctx = await group_repo.get_active_group_context_for_cart(
                initial_cart.cart_id,
                host_allergens=user.allergens,
            )
            if gctx is not None:
                active_group_session = {
                    "code": gctx["code"],
                    "participants": gctx.get("participant_rows") or [],
                    "combined_allergens": gctx.get("combined_allergens") or [],
                    "cart_items_by_person": [
                        {
                            "dish_id": i.dish_id,
                            "dish_name": i.dish_name,
                            "added_by_name": i.added_by_name or user.name,
                        }
                        for i in initial_cart.items
                    ],
                }
        except Exception as exc:  # noqa: BLE001
            logger.info("Skipping active group context for conv=%s: %s", conv_id, exc)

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
                        "weather_time_context": weather_time_context,
                        "active_group_session": active_group_session,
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
        detail = _format_exception_tree(run_error)
        logger.warning("Genie run error for conv=%s: %s", conv_id, detail)
        yield (
            "error",
            {
                "code": "AGENT_ERROR",
                "message": f"Genie failed to respond: {detail}",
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

    try:
        await chat_repo.append_message(
            conversation_id=conv_id,
            role="assistant",
            content=reply,
            tool_traces=traces,
            usage_meta=usage,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to persist assistant message conv=%s: %s", conv_id, exc)
    yield ("done", {"conversation_id": conv_id, "usage": usage})
