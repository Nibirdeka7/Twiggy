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
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.group_repo import GroupRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.services.cart_service import CartService
from app.services.confirmation_service import ConfirmationService, compute_cart_hash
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
    "active_order_preview",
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


_COMPLETED_ORDER_REPLY_RE = re.compile(
    r"(?:order\s+id\s*:|order\s+has\s+been\s+placed)",
    re.IGNORECASE,
)
_HIST_ORDER_ID_RE = re.compile(r"order(?:\s+id)?[:\s#]+([a-f0-9-]{6,})", re.IGNORECASE)
_HIST_FROM_REST_RE = re.compile(r"\bfrom\s+([A-Z][A-Za-z0-9 &'’-]{2,40}?)(?:[,.\n(]|$)")
_HIST_PRICE_RE = re.compile(r"₹\s*([0-9][0-9,]*)")


def _row_completed_order(row: dict[str, Any]) -> bool:
    if row.get("role") != "assistant":
        return False
    traces = row.get("tool_traces")
    if isinstance(traces, list):
        for t in traces:
            if not isinstance(t, dict):
                continue
            if t.get("internal") or t.get("kind") == "internal_retry":
                continue
            name = str(t.get("name") or t.get("tool") or "").strip()
            status = str(t.get("status") or "ok").lower()
            if name == "place_order" and status == "ok":
                return True
    content = str(row.get("content") or "")
    return bool(_COMPLETED_ORDER_REPLY_RE.search(content))


def _format_last_completed_order_summary(
    row: dict[str, Any],
    past_orders_summary: list[dict[str, Any]] | None = None,
) -> str:
    if past_orders_summary:
        latest = past_orders_summary[0]
        oid = str(latest.get("order_id") or "")[:6]
        rname = str(latest.get("restaurant_name") or "previous restaurant")
        total = latest.get("total_inr")
        status = str(latest.get("status") or "PLACED")
        total_part = f"₹{total}, " if total is not None else ""
        return (
            f"LAST COMPLETED ORDER: #{oid} from {rname} ({total_part}status: {status}) — "
            "already completed; treat any new food request as a brand-new order using live MCP tools."
        )
    content = str(row.get("content") or "")
    oid_m = _HIST_ORDER_ID_RE.search(content)
    rest_m = _HIST_FROM_REST_RE.search(content)
    prices = _HIST_PRICE_RE.findall(content)
    id_part = f"#{oid_m.group(1)[:6]}" if oid_m else "previous order"
    rest_part = f" from {rest_m.group(1).strip()}" if rest_m else ""
    price_part = f" (₹{prices[-1]})" if prices else ""
    return (
        f"LAST COMPLETED ORDER: {id_part}{rest_part}{price_part} — "
        "already completed; treat any new food request as a brand-new order using live MCP tools."
    )


def slice_history_after_completed_order(
    rows: list[dict[str, Any]],
    past_orders_summary: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Drop all chat messages up to and including the most recent completed order turn."""
    last_order_idx = -1
    for idx in range(len(rows) - 1, -1, -1):
        if _row_completed_order(rows[idx]):
            last_order_idx = idx
            break
    if last_order_idx == -1:
        return rows, None
    summary = _format_last_completed_order_summary(rows[last_order_idx], past_orders_summary)
    return rows[last_order_idx + 1 :], summary


def _rows_to_langchain_messages(rows: list[dict[str, Any]], latest_user_message: str) -> list[Any]:
    """Slice after the last completed order and return clean plain HumanMessage/AIMessage history."""
    sliced_rows, _ = slice_history_after_completed_order(rows)
    msgs: list[Any] = []
    for row in sliced_rows[-8:]:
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
    confirmation_repo: ConfirmationRepository | None = None,
    confirmation_service: ConfirmationService | None = None,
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

    # Hydrate bounded recent turns (last 8 messages) + compact working-memory/confirmation state from Neon PG
    # BEFORE appending the current user turn (zero in-memory MemorySaver!).
    try:
        recent_rows, persisted_state = await chat_repo.get_recent_messages_and_state(
            conversation_id=conv_id,
            user_id=user.user_id,
            limit=8,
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

    async def _fetch_active_confirmation(cart_dict: dict[str, Any]) -> dict[str, Any] | None:
        if confirmation_repo is None:
            return None
        items = list((cart_dict or {}).get("items") or [])
        rest_id = str((cart_dict or {}).get("restaurant_id") or "")
        if (cart_dict or {}).get("is_empty") or not rest_id or not items:
            return None
        try:
            cart_hash = compute_cart_hash(
                rest_id,
                [
                    (str(i["dish_id"]), int(i["quantity"]), int(i["unit_price_inr"]))
                    for i in items
                    if isinstance(i, dict) and i.get("dish_id")
                ],
            )
            return await confirmation_repo.get_active_confirmation(
                user.user_id,
                cart_hash=cart_hash,
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("Skipping active confirmation lookup for conv=%s: %s", conv_id, exc)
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
                    "recursion_limit": 14,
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
                            "active_confirmation": _fetch_active_confirmation,
                            "conversation_messages": _fetch_conversation_msgs,
                        },
                        "mcp_tools": mcp_tools,
                    }
                }
                sliced_rows, last_order_summary = slice_history_after_completed_order(recent_rows)
                initial_state: dict[str, Any] = {
                    **_compact_persisted_state(persisted_state),
                    "messages": _rows_to_langchain_messages(sliced_rows, message),
                    "last_completed_order_summary": last_order_summary,
                    # Always reset per-turn execution counters fresh on every /api/chat request.
                    "turn_succeeded_tools": [],
                    "turn_tool_traces": [],
                    "turn_tool_steps": 0,
                    "tool_rounds": 0,
                    "turn_tool_call_counts": {},
                    "guard_retries": 0,
                    "cart_guard_retried": False,
                    "force_final_text": False,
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

    succeeded_tools = set(final_state.get("turn_succeeded_tools") or [])
    if (
        confirmation_service is not None
        and "add_to_cart" in succeeded_tools
        and "preview_order" not in succeeded_tools
        and "place_order" not in succeeded_tools
    ):
        try:
            auto_preview = await confirmation_service.preview_order(user)
            final_state = dict(final_state)
            final_state["active_confirmation_id"] = auto_preview.confirmation_id
            final_state["preview_total_inr"] = auto_preview.total_inr
            final_state["preview_cart_hash"] = auto_preview.cart_hash
            final_state["requires_high_value_reconfirm"] = bool(
                auto_preview.requires_high_value_reconfirm
            )
            final_state["awaiting_confirmation"] = True
            final_state["active_order_preview"] = {
                "confirmation_id": auto_preview.confirmation_id,
                "total_inr": auto_preview.total_inr,
                "delivery_address": auto_preview.delivery_address,
                "requires_high_value_reconfirm": bool(auto_preview.requires_high_value_reconfirm),
                "expires_in_seconds": 300,
            }
            yield ("preview_ready", auto_preview.model_dump(mode="json"))
        except Exception as exc:  # noqa: BLE001
            logger.info("Skipping automatic post-add preview_order for conv=%s: %s", conv_id, exc)

    reply = ""
    for msg in reversed(final_state.get("messages") or []):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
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
