"""post_tool_sync node: updates working memory, tracks sanitized injections, and emits SSE side-events."""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig

from app.agent.state import GenieState


def _safe_json_loads(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


async def post_tool_sync(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    sse_emit: Callable[[str, dict[str, Any]], None] | None = configurable.get("sse_emit")

    last_results = list(state.get("last_tool_messages") or [])
    traces = list(state.get("turn_tool_traces") or [])
    succeeded_tools = list(state.get("turn_succeeded_tools") or [])
    injections_total = int(state.get("turn_injections_sanitized") or 0)
    known_safe_dishes: dict[str, list[str]] = {
        str(rid): list(ids)
        for rid, ids in (state.get("known_safe_dishes") or {}).items()
    }
    known_changed = False

    updates: dict[str, Any] = {
        "gate_blocked": False,
        "approved_place_order_args": None,
        "last_tool_messages": [],
    }

    for res in last_results:
        name = res["name"]
        args = res.get("args") or {}
        status = res.get("status") or "ok"
        latency_ms = int(res.get("latency_ms") or 0)
        error_text = res.get("error")
        payload = _safe_json_loads(res.get("content") or "") if status == "ok" else None
        inj_count = 0

        if payload is not None:
            if name == "search_restaurants":
                rests = payload.get("restaurants") or []
                inj_count = sum(1 for r in rests if r.get("injection_sanitized"))
                updates["last_shown_restaurants"] = [
                    {
                        "id": r.get("id"),
                        "name": r.get("name"),
                        "cuisine": r.get("cuisine"),
                        "rating": r.get("rating"),
                        "eta_mins": r.get("eta_mins"),
                        "min_safe_dish_price": r.get("min_safe_dish_price"),
                    }
                    for r in rests[:8]
                ]
                for r in rests:
                    rid = str(r.get("id") or "")
                    if not rid:
                        continue
                    bucket = known_safe_dishes.setdefault(rid, [])
                    for sd in r.get("sample_dishes") or []:
                        did = str(sd.get("id") or "") if isinstance(sd, dict) else ""
                        if did and did not in bucket:
                            bucket.append(did)
                            known_changed = True
            elif name == "get_menu":
                rest = payload.get("restaurant") or {}
                inj_count = 1 if rest.get("injection_sanitized") else 0
                rid = str(rest.get("id") or "")
                updates["selected_restaurant_id"] = rest.get("id")
                dishes = payload.get("safe_dishes") or []
                if rid:
                    bucket = known_safe_dishes.setdefault(rid, [])
                    for d in dishes:
                        if d.get("blocked_reason"):
                            continue
                        did = str(d.get("id") or "")
                        if did and did not in bucket:
                            bucket.append(did)
                            known_changed = True
                updates["last_shown_dishes"] = [
                    {
                        "id": d.get("id"),
                        "restaurant_id": d.get("restaurant_id") or rid,
                        "name": d.get("name"),
                        "price": d.get("price"),
                        "spice_level": d.get("spice_level"),
                        "veg_type": d.get("veg_type"),
                        "jain_friendly": bool(d.get("jain_friendly")),
                        "rating": d.get("rating"),
                    }
                    for d in dishes[:15]
                    if not d.get("blocked_reason")
                ]
            elif name == "add_to_cart":
                cart = payload.get("cart")
                updates["last_added_dish_id"] = args.get("dish_id")
                updates["active_confirmation_id"] = None
                updates["active_order_preview"] = None
                updates["preview_total_inr"] = None
                updates["preview_cart_hash"] = None
                updates["awaiting_confirmation"] = False
                updates["requires_high_value_reconfirm"] = False
                updates["user_confirmed_preview"] = False
                updates["user_confirmed_high_value"] = False
                if cart is not None:
                    updates["cart_snapshot"] = cart
                    if sse_emit is not None:
                        sse_emit("cart_updated", {"cart": cart})
            elif name == "view_cart":
                updates["cart_snapshot"] = payload
            elif name == "preview_order":
                new_hash = payload.get("cart_hash")
                cart_mutated_in_loop = "active_confirmation_id" in updates and updates["active_confirmation_id"] is None
                same_active_cart = (
                    not cart_mutated_in_loop
                    and bool(state.get("awaiting_confirmation"))
                    and bool(state.get("active_confirmation_id"))
                    and bool(new_hash)
                    and new_hash == state.get("preview_cart_hash")
                )
                updates["active_confirmation_id"] = payload.get("confirmation_id")
                updates["active_order_preview"] = {
                    "confirmation_id": payload.get("confirmation_id"),
                    "total_inr": payload.get("total_inr"),
                    "delivery_address": payload.get("delivery_address") or "",
                    "requires_high_value_reconfirm": bool(
                        payload.get("requires_high_value_reconfirm")
                    ),
                    "expires_in_seconds": 300,
                }
                updates["preview_total_inr"] = payload.get("total_inr")
                updates["preview_cart_hash"] = new_hash
                updates["requires_high_value_reconfirm"] = bool(
                    payload.get("requires_high_value_reconfirm")
                )
                updates["awaiting_confirmation"] = True
                if not same_active_cart:
                    updates["user_confirmed_preview"] = False
                    updates["user_confirmed_high_value"] = False
                if sse_emit is not None:
                    sse_emit("preview_ready", payload)
            elif name == "place_order":
                order_id = payload.get("order_id")
                updates["active_order_id"] = order_id
                updates["active_confirmation_id"] = None
                updates["active_order_preview"] = None
                updates["preview_total_inr"] = None
                updates["preview_cart_hash"] = None
                updates["awaiting_confirmation"] = False
                updates["requires_high_value_reconfirm"] = False
                updates["user_confirmed_preview"] = False
                updates["user_confirmed_high_value"] = False
                empty_cart = {
                    "is_empty": True,
                    "restaurant_id": None,
                    "restaurant_name": None,
                    "items": [],
                    "subtotal_inr": 0,
                    "delivery_fee_inr": 0,
                    "total_inr": 0,
                    "user_budget_inr": (state.get("user_profile") or {}).get("default_budget", 500),
                    "over_budget": False,
                    "requires_high_value_reconfirm": False,
                    "high_value_warning": None,
                    "eta_mins": None,
                }
                updates["cart_snapshot"] = empty_cart
                if sse_emit is not None:
                    sse_emit(
                        "order_placed",
                        {
                            "order_id": order_id,
                            "status": payload.get("status", "PLACED"),
                            "restaurant_name": payload.get("restaurant_name"),
                            "total_inr": payload.get("total_inr"),
                            "eta_mins": payload.get("eta_mins"),
                        },
                    )
                    sse_emit("cart_updated", {"cart": empty_cart})

        if status == "ok" and name not in succeeded_tools:
            succeeded_tools.append(name)

        injections_total += inj_count
        is_internal = bool(res.get("internal")) or res.get("kind") == "internal_retry"
        trace_kind = str(res.get("kind") or ("tool" if status == "ok" else "guardrail"))
        if inj_count > 0 and not is_internal:
            trace_kind = "guardrail"
        elif (
            status == "ok"
            and payload is not None
            and name == "preview_order"
            and bool(payload.get("requires_high_value_reconfirm"))
        ):
            trace_kind = "guardrail"
        trace = {
            "name": name,
            "args": args,
            "status": status,
            "kind": trace_kind,
            "internal": is_internal,
            "latency_ms": latency_ms,
            "injections_sanitized": inj_count,
            "error": error_text,
        }
        traces.append(trace)
        # Do not leak internal agent self-correction retries into the user-facing SSE stream.
        if sse_emit is not None and not is_internal:
            sse_emit(
                "tool_end",
                {
                    "tool": name,
                    "args": args,
                    "latency_ms": latency_ms,
                    "status": status,
                    "kind": trace_kind,
                    "internal": False,
                    "injections_sanitized": inj_count,
                    "error": error_text,
                },
            )

    updates["turn_tool_traces"] = traces
    updates["turn_succeeded_tools"] = succeeded_tools
    updates["turn_injections_sanitized"] = injections_total
    if known_changed:
        updates["known_safe_dishes"] = known_safe_dishes
    return updates
