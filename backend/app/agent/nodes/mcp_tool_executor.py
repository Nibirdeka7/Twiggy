"""mcp_tool_executor node: executes read-only tools concurrently and mutating tools sequentially."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Callable

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agent.client.mcp_client import MCPSessionClient, call_mcp_tool
from app.agent.nodes.routing import MAX_TOOL_ROUNDS, MAX_TOOL_STEPS
from app.agent.state import GenieState

perf_logger = logging.getLogger("twiggy.perf")
logger = logging.getLogger("twiggy.agent")

READ_ONLY_TOOLS = frozenset({"search_restaurants", "get_menu", "view_cart", "track_order"})
MAX_IDENTICAL_CALLS_PER_TURN = 2


def _normalize_dish_label(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _parse_error_payload(raw_text: str | None) -> dict[str, Any] | None:
    if not raw_text:
        return None
    try:
        parsed = json.loads(raw_text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _find_exact_dish_match(
    content: str | None,
    error_text: str | None,
    expected_dish_name: str,
    failed_dish_id: str,
) -> str | None:
    """Extract an exact case-insensitive dish_id match from DISH_NAME_MISMATCH details."""
    target = _normalize_dish_label(expected_dish_name)
    if not target:
        return None

    for candidate in (content, error_text):
        parsed = _parse_error_payload(candidate)
        if not parsed:
            continue
        code = parsed.get("code")
        details = parsed.get("details")
        if isinstance(parsed.get("error"), dict):
            code = code or parsed["error"].get("code")
            details = details or parsed["error"].get("details")
        if code != "DISH_NAME_MISMATCH" and "DISH_NAME_MISMATCH" not in (candidate or ""):
            continue
        matching = (details or {}).get("matching_dishes") if isinstance(details, dict) else None
        if not isinstance(matching, list):
            continue
        for item in matching:
            if not isinstance(item, dict):
                continue
            cand_id = str(item.get("dish_id") or "").strip()
            cand_name = _normalize_dish_label(str(item.get("name") or ""))
            if cand_id and cand_id != failed_dish_id and cand_name == target:
                return cand_id
    return None


def _classify_blocked_error(content: str | None, error_text: str | None) -> tuple[str, bool]:
    """Classify a blocked/error tool result into ('guardrail'|'internal_retry', internal)."""
    combined = f"{content or ''} {error_text or ''}"
    for internal_marker in (
        "has not been fetched for restaurant",
        "Cart is currently empty. Call add_to_cart",
        "Duplicate tool call skipped",
        "Tool step limit",
    ):
        if internal_marker in combined:
            return "internal_retry", True
    return "guardrail", False


def _tool_call_key(name: str, args: dict[str, Any]) -> str:
    return f"{name}:{json.dumps(args, sort_keys=True, default=str)}"


async def _run_single_tool(
    *,
    tc: dict[str, Any],
    bearer_token: str,
    mcp_session: MCPSessionClient | None,
    approved_place_order_args: dict[str, Any] | None,
    sse_emit: Callable[[str, dict[str, Any]], None] | None,
    emit_start: bool = True,
) -> dict[str, Any]:
    name = tc["name"]
    args = dict(tc.get("args") or {})
    call_id = tc.get("id") or name

    if name == "place_order" and approved_place_order_args:
        args["confirmation_id"] = approved_place_order_args["confirmation_id"]
        if approved_place_order_args.get("confirm_high_value"):
            args["confirm_high_value"] = True

    if emit_start and sse_emit is not None:
        sse_emit("tool_start", {"tool": name, "args": args})

    started = time.perf_counter()
    error_text: str | None = None
    trace_kind = "tool"
    internal = False
    try:
        if mcp_session is not None:
            content, is_error = await mcp_session.call_tool(name, args)
        else:
            content, is_error = await call_mcp_tool(bearer_token, name, args)
        status = "blocked" if is_error else "ok"
        if is_error:
            error_text = content
            trace_kind, internal = _classify_blocked_error(content, error_text)
    except Exception as exc:  # noqa: BLE001
        content = json.dumps({"error": str(exc)})
        status = "error"
        error_text = str(exc)
        trace_kind = "guardrail"

    mcp_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info(
        "[perf] tool_executor tool=%s mcp_ms=%d reused_session=%s status=%s kind=%s",
        name,
        mcp_ms,
        mcp_session is not None,
        status,
        trace_kind,
    )
    return {
        "call_id": call_id,
        "name": name,
        "args": args,
        "content": content,
        "status": status,
        "kind": trace_kind,
        "internal": internal,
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
    rounds = int(state.get("tool_rounds") or 0)
    next_rounds = rounds + 1
    call_counts = dict(state.get("turn_tool_call_counts") or {})

    remaining = max(0, MAX_TOOL_STEPS - steps)
    allowed_calls = tool_calls[:remaining]
    skipped_calls = tool_calls[remaining:]

    # Duplicate identical tool-call breaker (allow at most 2 identical calls per turn).
    deduped_allowed: list[dict[str, Any]] = []
    results_by_id: dict[str, dict[str, Any]] = {}
    for tc in allowed_calls:
        name = tc["name"]
        args = dict(tc.get("args") or {})
        call_id = tc.get("id") or name
        key = _tool_call_key(name, args)
        prev_count = int(call_counts.get(key) or 0)
        if prev_count >= MAX_IDENTICAL_CALLS_PER_TURN:
            dup_msg = (
                f"Duplicate tool call skipped: you already called '{name}' with identical arguments "
                f"{MAX_IDENTICAL_CALLS_PER_TURN} times in this turn. Use the existing result and reply to the user now."
            )
            results_by_id[call_id] = {
                "call_id": call_id,
                "name": name,
                "args": args,
                "content": json.dumps({"error": dup_msg}),
                "status": "blocked",
                "kind": "internal_retry",
                "internal": True,
                "latency_ms": 0,
                "error": dup_msg,
            }
            continue
        call_counts[key] = prev_count + 1
        deduped_allowed.append(tc)

    read_calls = [tc for tc in deduped_allowed if tc["name"] in READ_ONLY_TOOLS]
    write_calls = [tc for tc in deduped_allowed if tc["name"] not in READ_ONLY_TOOLS]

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
                    "kind": "guardrail",
                    "internal": False,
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
                        "kind": "guardrail",
                        "internal": False,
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
                    "kind": "internal_retry",
                    "internal": True,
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

            # Silent single auto-resolve when DISH_NAME_MISMATCH returns an exact case-insensitive match.
            expected_name = str(args.get("expected_dish_name") or "").strip()
            if res["status"] == "blocked" and expected_name:
                exact_dish_id = _find_exact_dish_match(
                    res.get("content"),
                    res.get("error"),
                    expected_name,
                    req_dish,
                )
                if exact_dish_id:
                    logger.info(
                        "Auto-resolved DISH_NAME_MISMATCH: restaurant=%s %s -> %s (%s)",
                        req_rest,
                        req_dish,
                        exact_dish_id,
                        expected_name,
                    )
                    retry_args = {**args, "dish_id": exact_dish_id}
                    retry_tc = {**tc, "args": retry_args}
                    retry_res = await _run_single_tool(
                        tc=retry_tc,
                        bearer_token=bearer_token,
                        mcp_session=mcp_session,
                        approved_place_order_args=approved_args,
                        sse_emit=sse_emit,
                        emit_start=False,
                    )
                    if retry_res["status"] == "ok":
                        res = retry_res
                        req_dish = exact_dish_id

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
                "kind": "internal_retry",
                "internal": True,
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

    next_steps = steps + len(ordered_results)
    hit_limit = next_rounds >= MAX_TOOL_ROUNDS or next_steps >= MAX_TOOL_STEPS
    return {
        "messages": tool_messages,
        "turn_tool_steps": next_steps,
        "tool_rounds": next_rounds,
        "turn_tool_call_counts": call_counts,
        "force_final_text": hit_limit,
        "turn_restaurant_conflict": conflict_this_turn,
        "last_tool_messages": ordered_results,
    }
