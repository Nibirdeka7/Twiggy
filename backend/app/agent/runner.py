"""Async SSE generator orchestrating Genie v0.3 runs and Neon PG message persistence."""

from __future__ import annotations

import asyncio
import logging
import re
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

_BULK_QTY_RE = re.compile(r"\b([6-9]|[1-9]\d+)\s+[a-zA-Z]")
_BULK_HIGH_VALUE_NOTE = (
    "\n\nNote: Ordering this quantity will likely exceed the ₹2,000 high-value order threshold, "
    "so I'll ask for your explicit confirmation before placing the order."
)


def ensure_bulk_high_value_note(user_message: str, reply: str) -> tuple[str, str]:
    """Append a ₹2,000 threshold note when a bulk-quantity request reply omits it."""
    if (
        _BULK_QTY_RE.search(user_message or "")
        and "2,000" not in reply
        and "2000" not in reply
    ):
        return reply + _BULK_HIGH_VALUE_NOTE, _BULK_HIGH_VALUE_NOTE
    return reply, ""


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


_PERSISTED_STATE_KEYS: tuple[str, ...] = (
    "selected_restaurant_id",
    "last_added_dish_id",
    "last_shown_restaurants",
    "last_shown_dishes",
    "known_safe_dishes",
    "active_confirmation_id",
    "preview_total_inr",
    "preview_cart_hash",
    "awaiting_confirmation",
    "requires_high_value_reconfirm",
    "user_confirmed_preview",
    "user_confirmed_high_value",
    "active_order_id",
)


def _compact_persisted_state(state: dict[str, Any]) -> dict[str, Any]:
    """Extract only bounded working-memory/confirmation keys for Neon PG persistence."""
    compact: dict[str, Any] = {}
    for key in _PERSISTED_STATE_KEYS:
        if key not in state:
            continue
        val = state[key]
        if key == "last_shown_restaurants" and isinstance(val, list):
            val = val[:8]
        elif key == "last_shown_dishes" and isinstance(val, list):
            val = val[:15]
        elif key == "known_safe_dishes" and isinstance(val, dict):
            # Keep bounded to at most 20 restaurants, 50 dish IDs each.
            items = list(val.items())[-20:]
            val = {str(k): list(v)[:50] for k, v in items if isinstance(v, list)}
        compact[key] = val
    return compact


def _rows_to_langchain_messages(rows: list[dict[str, Any]], latest_user_message: str) -> list[Any]:
    """Convert bounded DB message rows into alternating HumanMessage/AIMessage objects."""
    msgs: list[Any] = []
    for row in rows:
        role = row.get("role")
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            msgs.append(HumanMessage(content=content))
        elif role == "assistant":
            msgs.append(AIMessage(content=content))
    # Avoid duplicating the latest human message if caller already appended it.
    if not msgs or not isinstance(msgs[-1], HumanMessage) or msgs[-1].content != latest_user_message.strip():
        msgs.append(HumanMessage(content=latest_user_message))
    return msgs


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

    # Hydrate bounded recent turns + compact working-memory/confirmation state from Neon PG
    # BEFORE appending the current user turn (zero in-memory MemorySaver!).
    try:
        recent_rows, persisted_state = await chat_repo.get_recent_messages_and_state(
            conversation_id=conv_id,
            user_id=user.user_id,
            limit=12,
        )
    except Exception as exc:  # noqa: BLE001
        logger.info("Starting with fresh agent state for conv=%s: %s", conv_id, exc)
        recent_rows, persisted_state = [], {}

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

    async def _fetch_cart() -> dict[str, Any]:
        return (await cart_service.view_cart(user)).model_dump()

    async def _fetch_past_orders() -> list[dict[str, Any]]:
        order_list = await order_service.list_orders(user)
        return _summarize_past_orders(order_list.items, limit=3)

    async def _fetch_group(cart_dict: dict[str, Any]) -> dict[str, Any] | None:
        cart_id = cart_dict.get("cart_id")
        if group_repo is None or not cart_id:
            return None
        try:
            gctx = await group_repo.get_active_group_context_for_cart(
                str(cart_id),
                host_allergens=user.allergens,
            )
            if gctx is None:
                return None
            return {
                "code": gctx["code"],
                "participants": gctx.get("participant_rows") or [],
                "combined_allergens": gctx.get("combined_allergens") or [],
                "cart_items_by_person": [
                    {
                        "dish_id": i.get("dish_id"),
                        "dish_name": i.get("dish_name"),
                        "added_by_name": i.get("added_by_name") or user.name,
                    }
                    for i in (cart_dict.get("items") or [])
                ],
            }
        except Exception as exc:  # noqa: BLE001
            logger.info("Skipping active group context for conv=%s: %s", conv_id, exc)
            return None

    async def _fetch_conversation_msgs() -> list[dict[str, Any]] | None:
        try:
            _, msg_rows = await chat_repo.get_conversation_with_messages(
                conversation_id=conv_id,
                user_id=user.user_id,
            )
            return msg_rows
        except Exception:  # noqa: BLE001
            return None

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
                        "restaurant_lookup": (
                            restaurant_repo.get_restaurant if restaurant_repo is not None else None
                        ),
                        "context_fetchers": {
                            "cart_snapshot": _fetch_cart,
                            "past_orders_summary": _fetch_past_orders,
                            "weather_time_context": _safe_weather,
                            "active_group_from_cart": _fetch_group,
                            "conversation_messages": _fetch_conversation_msgs,
                        },
                        "mcp_tools": mcp_tools,
                    }
                }
                initial_state: dict[str, Any] = {
                    **_compact_persisted_state(persisted_state),
                    "messages": _rows_to_langchain_messages(recent_rows, message),
                }
                final_state = await asyncio.wait_for(
                    genie_graph.ainvoke(initial_state, config=config),
                    timeout=90.0,
                )
        except asyncio.TimeoutError:
            run_error = TimeoutError("Genie timed out while waiting for upstream response (>90s).")
        except Exception as exc:  # noqa: BLE001
            run_error = exc
        finally:
            event_queue.put_nowait(None)

    task = asyncio.create_task(_execute_graph())
    emitted_tokens = False
    try:
        while True:
            item = await event_queue.get()
            if item is None:
                break
            ev_name, ev_payload = item
            if ev_name == "token" and ev_payload.get("delta"):
                emitted_tokens = True
            yield (ev_name, ev_payload)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)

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
    reply, added_note = ensure_bulk_high_value_note(message, reply)
    if not emitted_tokens and reply:
        yield ("token", {"delta": reply})
    elif emitted_tokens and added_note:
        yield ("token", {"delta": added_note})

    traces = list(final_state.get("turn_tool_traces") or [])
    usage = dict(final_state.get("turn_usage") or {})
    usage["injections_sanitized"] = int(final_state.get("turn_injections_sanitized") or 0)

    try:
        await chat_repo.save_agent_state(
            conversation_id=conv_id,
            user_id=user.user_id,
            agent_state=_compact_persisted_state(final_state),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to persist agent state conv=%s: %s", conv_id, exc)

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
