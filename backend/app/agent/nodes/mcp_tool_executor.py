"""mcp_tool_executor node: executes read-only tools concurrently and mutating tools sequentially."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agent.client.mcp_client import MCPSessionClient, call_mcp_tool
from app.agent.nodes.routing import MAX_TOOL_STEPS
from app.agent.state import GenieState

perf_logger = logging.getLogger("twiggy.perf")

READ_ONLY_TOOLS = frozenset({"search_restaurants", "get_menu", "view_cart", "track_order"})


async def _run_single_tool(
    *,
    tc: dict[str, Any],
    bearer_token: str,
    mcp_session: MCPSessionClient | None,
    approved_place_order_args: dict[str, Any] | None,
    sse_emit: Callable[[str, dict[str, Any]], None] | None,
) -> dict[str, Any]:
    name = tc["name"]
    args = dict(tc.get("args") or {})
    call_id = tc.get("id") or name

    if name == "place_order" and approved_place_order_args:
        args["confirmation_id"] = approved_place_order_args["confirmation_id"]
        if approved_place_order_args.get("confirm_high_value"):
            args["confirm_high_value"] = True

    if sse_emit is not None:
        sse_emit("tool_start", {"tool": name, "args": args})

    started = time.perf_counter()
    error_text: str | None = None
    try:
        if mcp_session is not None:
            content, is_error = await mcp_session.call_tool(name, args)
        else:
            content, is_error = await call_mcp_tool(bearer_token, name, args)
        status = "blocked" if is_error else "ok"
        if is_error:
            error_text = content
    except Exception as exc:  # noqa: BLE001
        content = json.dumps({"error": str(exc)})
        status = "error"
        error_text = str(exc)

    mcp_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info(
        "[perf] tool_executor tool=%s mcp_ms=%d reused_session=%s status=%s",
        name,
        mcp_ms,
        mcp_session is not None,
        status,
    )
    return {
        "call_id": call_id,
        "name": name,
        "args": args,
        "content": content,
        "status": status,
        "latency_ms": mcp_ms,
        "error": error_text,
    }


async def mcp_tool_executor(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    bearer_token: str = configurable.get("bearer_token") or ""
    mcp_session: MCPSessionClient | None = configurable.get("mcp_session")
    sse_emit: Callable[[str, dict[str, Any]], None] | None = configurable.get("sse_emit")
    restaurant_lookup: Callable[[str], Any] | None = configurable.get("restaurant_lookup")
    approved_args = state.get("approved_place_order_args")

    messages = list(state.get("messages") or [])
    last_msg = messages[-1] if messages else None
    tool_calls = list(last_msg.tool_calls) if isinstance(last_msg, AIMessage) else []

    steps = int(state.get("turn_tool_steps") or 0)
    remaining = max(0, MAX_TOOL_STEPS - steps)
    allowed_calls = tool_calls[:remaining]
    skipped_calls = tool_calls[remaining:]

    read_calls = [tc for tc in allowed_calls if tc["name"] in READ_ONLY_TOOLS]
    write_calls = [tc for tc in allowed_calls if tc["name"] not in READ_ONLY_TOOLS]

    results_by_id: dict[str, dict[str, Any]] = {}

    if read_calls:
        read_results = await asyncio.gather(
            *[
                _run_single_tool(
                    tc=tc,
                    bearer_token=bearer_token,
                    mcp_session=mcp_session,
                    approved_place_order_args=approved_args,
                    sse_emit=sse_emit,
                )
                for tc in read_calls
            ]
        )
        for res in read_results:
            results_by_id[res["call_id"]] = res

    known_safe_dishes: dict[str, list[str]] = state.get("known_safe_dishes") or {}
    cart_snap = state.get("cart_snapshot") or {}
    cart_items = list(cart_snap.get("items") or [])
    cart_rest_id = str(cart_snap.get("restaurant_id") or "")
    cart_dish_ids = {str(i.get("dish_id")) for i in cart_items if i.get("dish_id")}
    cart_nonempty = (not bool(cart_snap.get("is_empty", True))) and len(cart_items) > 0
    conflict_this_turn = bool(state.get("turn_restaurant_conflict"))

    for tc in write_calls:
        name = tc["name"]
        args = dict(tc.get("args") or {})
        call_id = tc.get("id") or name

        if name == "add_to_cart":
            req_rest = str(args.get("restaurant_id") or "").strip()
            req_dish = str(args.get("dish_id") or "").strip()
            qty = args.get("quantity", 1)
            mode = args.get("mode", "increment")
            clear_other = bool(args.get("clear_other_restaurant", False))

            if clear_other and conflict_this_turn:
                block_msg = (
                    "Do NOT clear the existing cart automatically in the same turn. "
                    "Stop and ask the user explicitly whether they want to clear their current items "
                    "(mentioning any friend-added group items) and switch restaurants."
                )
                results_by_id[call_id] = {
                    "call_id": call_id,
                    "name": name,
                    "args": args,
                    "content": json.dumps({"error": block_msg}),
                    "status": "blocked",
                    "latency_ms": 0,
                    "error": block_msg,
                }
                continue

            in_known = req_dish in (known_safe_dishes.get(req_rest) or [])
            in_cart = req_dish in cart_dish_ids and (not cart_rest_id or cart_rest_id == req_rest)
            is_removal = mode == "set" and int(qty) == 0

            # Check closed-restaurant BEFORE the "dish not fetched" guard so closed
            # restaurants immediately report RESTAURANT_CLOSED instead of prompting get_menu.
            if restaurant_lookup is not None and req_rest and not is_removal:
                rest_meta = await restaurant_lookup(req_rest)
                if rest_meta is not None and not bool(rest_meta.get("is_open", True)):
                    closed_msg = (
                        f"RESTAURANT_CLOSED: {rest_meta.get('name') or req_rest} ({req_rest}) "
                        f"is currently closed (open hours: {rest_meta.get('open_hours') or 'unknown'}) "
                        "and cannot accept orders. Inform the user clearly that this restaurant is closed/unavailable."
                    )
                    results_by_id[call_id] = {
                        "call_id": call_id,
                        "name": name,
                        "args": args,
                        "content": json.dumps({"error": closed_msg, "code": "RESTAURANT_CLOSED"}),
                        "status": "blocked",
                        "latency_ms": 0,
                        "error": closed_msg,
                    }
                    continue

            if not in_known and not in_cart:
                block_msg = (
                    f"Dish ID '{req_dish}' has not been fetched for restaurant '{req_rest}'. "
                    f"Call get_menu(restaurant_id='{req_rest}') first and pick an exact dish_id from safe_dishes."
                )
                results_by_id[call_id] = {
                    "call_id": call_id,
                    "name": name,
                    "args": args,
                    "content": json.dumps({"error": block_msg}),
                    "status": "blocked",
                    "latency_ms": 0,
                    "error": block_msg,
                }
                continue

            res = await _run_single_tool(
                tc=tc,
                bearer_token=bearer_token,
                mcp_session=mcp_session,
                approved_place_order_args=approved_args,
                sse_emit=sse_emit,
            )
            results_by_id[res["call_id"]] = res
            if res["status"] == "ok":
                if mode == "set" and int(qty) == 0:
                    cart_dish_ids.discard(req_dish)
                    if not cart_dish_ids:
                        cart_nonempty = False
                else:
                    cart_dish_ids.add(req_dish)
                    cart_rest_id = req_rest
                    cart_nonempty = True
            elif "CART_RESTAURANT_CONFLICT" in (res.get("content") or "") or "CART_RESTAURANT_CONFLICT" in (
                res.get("error") or ""
            ):
                conflict_this_turn = True
            continue

        if name == "preview_order" and not cart_nonempty:
            block_msg = (
                "Cart is currently empty. Call add_to_cart with an exact verified dish_id "
                "before calling preview_order."
            )
            results_by_id[call_id] = {
                "call_id": call_id,
                "name": name,
                "args": args,
                "content": json.dumps({"error": block_msg}),
                "status": "blocked",
                "latency_ms": 0,
                "error": block_msg,
            }
            continue

        res = await _run_single_tool(
            tc=tc,
            bearer_token=bearer_token,
            mcp_session=mcp_session,
            approved_place_order_args=approved_args,
            sse_emit=sse_emit,
        )
        results_by_id[res["call_id"]] = res

    ordered_results: list[dict[str, Any]] = []
    tool_messages: list[ToolMessage] = []
    for tc in allowed_calls:
        call_id = tc.get("id") or tc["name"]
        res = results_by_id[call_id]
        ordered_results.append(res)
        tool_messages.append(
            ToolMessage(content=res["content"], tool_call_id=res["call_id"], name=res["name"])
        )

    for tc in skipped_calls:
        call_id = tc.get("id") or tc["name"]
        msg = json.dumps({"error": f"Tool step limit ({MAX_TOOL_STEPS}) reached for this turn."})
        tool_messages.append(ToolMessage(content=msg, tool_call_id=call_id, name=tc["name"]))

    return {
        "messages": tool_messages,
        "turn_tool_steps": steps + len(ordered_results),
        "turn_restaurant_conflict": conflict_this_turn,
        "last_tool_messages": ordered_results,
    }
