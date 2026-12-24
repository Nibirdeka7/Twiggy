"""confirmation_gate node: deterministic code wall blocking unconfirmed place_order calls."""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agent.state import GenieState
from app.schemas.order import HIGH_VALUE_THRESHOLD_INR


async def confirmation_gate(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    sse_emit: Callable[[str, dict[str, Any]], None] | None = configurable.get("sse_emit")

    messages = list(state.get("messages") or [])
    last_msg = messages[-1] if messages else None
    tool_calls = last_msg.tool_calls if isinstance(last_msg, AIMessage) else []

    active_conf_id = state.get("active_confirmation_id")
    awaiting = bool(state.get("awaiting_confirmation"))
    confirmed_preview = bool(state.get("user_confirmed_preview"))
    preview_total = int(state.get("preview_total_inr") or 0)
    requires_hv = bool(state.get("requires_high_value_reconfirm")) or (
        preview_total > HIGH_VALUE_THRESHOLD_INR
    )
    confirmed_hv = bool(state.get("user_confirmed_high_value"))
    cart_snap = state.get("cart_snapshot")
    cart_explicitly_empty = isinstance(cart_snap, dict) and (
        cart_snap.get("is_empty") is True
        or ("items" in cart_snap and len(cart_snap.get("items") or []) == 0)
    )

    block_reason: str | None = None
    if cart_explicitly_empty:
        block_reason = (
            "BLOCKED by confirmation_gate: Your cart is currently empty (the previous order "
            "has already been placed or cleared). Do NOT call place_order or ask to confirm "
            "an old order — clearly tell the user their order is already placed / cart is "
            "empty and ask what they would like to order next."
        )
    elif not active_conf_id or not awaiting:
        block_reason = (
            "BLOCKED by confirmation_gate: You must call preview_order first and show the itemized "
            "summary, exact total, and ETA to the user before placing an order."
        )
    elif not confirmed_preview:
        block_reason = (
            "BLOCKED by confirmation_gate: Wait for the user to explicitly confirm (e.g. 'yes' / "
            "'confirm') in a new message before calling place_order."
        )

    if block_reason is None:
        return {
            "gate_blocked": False,
            "approved_place_order_args": {
                "confirmation_id": active_conf_id,
                "confirm_high_value": bool(confirmed_hv or requires_hv),
            },
        }

    # Emit synthetic ToolMessages for ALL tool calls in this AIMessage so Bedrock
    # tool_use / tool_result pairs stay balanced.
    traces = list(state.get("turn_tool_traces") or [])
    tool_messages: list[ToolMessage] = []
    for tc in tool_calls:
        name = tc["name"]
        args = tc.get("args") or {}
        call_id = tc.get("id") or name
        if name == "place_order":
            msg = block_reason
            trace = {
                "name": name,
                "args": args,
                "status": "blocked",
                "latency_ms": 0,
                "injections_sanitized": 0,
                "error": block_reason,
            }
            traces.append(trace)
            if sse_emit is not None:
                sse_emit("tool_end", {
                    "tool": name,
                    "args": args,
                    "latency_ms": 0,
                    "status": "blocked",
                    "injections_sanitized": 0,
                    "error": block_reason,
                })
        else:
            msg = (
                "Deferred because place_order in the same turn was blocked by confirmation_gate. "
                "Call this tool separately if still needed."
            )
        tool_messages.append(ToolMessage(content=json.dumps({"error": msg}), tool_call_id=call_id, name=name))

    return {
        "messages": tool_messages,
        "gate_blocked": True,
        "approved_place_order_args": None,
        "turn_tool_steps": int(state.get("turn_tool_steps") or 0) + 1,
        "turn_tool_traces": traces,
    }
