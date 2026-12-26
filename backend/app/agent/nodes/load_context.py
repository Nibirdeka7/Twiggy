"""load_context node: refreshes profile, cart, past orders, and evaluates human confirmation turns."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from app.agent.state import GenieState
from app.schemas.order import HIGH_VALUE_THRESHOLD_INR

_AFFIRMATIVE_RE = re.compile(
    r"\b(?:yes|yeah|yep|yup|confirm|confirmed|go ahead|place it|place the order|order it|haan|ha|kar do|order kar do|pakka|sure)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(?:no|nope|wait|cancel|change|swap|nahi|mat|stop|hold|don't|dont|modify|edit|remove|different)\b",
    re.IGNORECASE,
)


def _latest_human_text(state: GenieState) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            if isinstance(msg.content, str):
                return msg.content.strip()
            if isinstance(msg.content, list):
                return " ".join(
                    str(b.get("text", ""))
                    for b in msg.content
                    if isinstance(b, dict) and b.get("type") == "text"
                ).strip()
    return ""


async def load_context(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    user_profile = configurable.get("user_profile") or state.get("user_profile") or {}
    fetchers: dict[str, Any] = configurable.get("context_fetchers") or {}

    async def _resolve(key: str, default: Any) -> Any:
        fn = fetchers.get(key)
        if callable(fn):
            return await fn()
        return default

    # Fetch independent turn inputs concurrently when async fetchers are provided.
    cart_snapshot, past_orders_summary, weather_time_context, active_group_session, _conv_msgs = (
        await asyncio.gather(
            _resolve(
                "cart_snapshot",
                configurable.get("cart_snapshot") or state.get("cart_snapshot") or {},
            ),
            _resolve(
                "past_orders_summary",
                configurable.get("past_orders_summary") or [],
            ),
            _resolve(
                "weather_time_context",
                configurable.get("weather_time_context"),
            ),
            _resolve(
                "active_group_session",
                configurable.get("active_group_session"),
            ),
            _resolve("conversation_messages", None),
        )
    )
    if active_group_session is None and callable(fetchers.get("active_group_from_cart")):
        active_group_session = await fetchers["active_group_from_cart"](cart_snapshot)

    db_active_conf: dict[str, Any] | None = None
    if callable(fetchers.get("active_confirmation")):
        db_active_conf = await fetchers["active_confirmation"](cart_snapshot)
    elif isinstance(configurable.get("active_confirmation"), dict):
        db_active_conf = configurable["active_confirmation"]

    known_safe_dishes: dict[str, list[str]] = {
        str(rid): list(ids)
        for rid, ids in (state.get("known_safe_dishes") or {}).items()
    }
    cart_rid = str((cart_snapshot or {}).get("restaurant_id") or "").strip()
    if cart_rid:
        bucket = known_safe_dishes.setdefault(cart_rid, [])
        for item in (cart_snapshot or {}).get("items") or []:
            did = str(item.get("dish_id") or "").strip() if isinstance(item, dict) else ""
            if did and did not in bucket:
                bucket.append(did)

    cart_explicitly_empty = isinstance(cart_snapshot, dict) and (
        cart_snapshot.get("is_empty") is True
        or ("items" in cart_snapshot and len(cart_snapshot.get("items") or []) == 0)
    )
    eff_conf_id = state.get("active_confirmation_id")
    eff_preview_total = state.get("preview_total_inr")
    eff_preview_hash = state.get("preview_cart_hash")
    eff_requires_hv = bool(state.get("requires_high_value_reconfirm"))
    eff_awaiting = bool(state.get("awaiting_confirmation"))
    active_order_preview: dict[str, Any] | None = None

    if db_active_conf and not cart_explicitly_empty:
        eff_conf_id = str(db_active_conf.get("id") or db_active_conf.get("confirmation_id") or "")
        eff_preview_total = int(db_active_conf.get("total_inr") or 0)
        eff_preview_hash = str(db_active_conf.get("cart_hash") or "") or eff_preview_hash
        eff_requires_hv = bool(db_active_conf.get("requires_high_value_reconfirm")) or (
            eff_preview_total > HIGH_VALUE_THRESHOLD_INR
        )
        eff_awaiting = bool(eff_conf_id)
        active_order_preview = {
            "confirmation_id": eff_conf_id,
            "total_inr": eff_preview_total,
            "delivery_address": str(db_active_conf.get("delivery_address") or ""),
            "requires_high_value_reconfirm": eff_requires_hv,
            "expires_in_seconds": int(db_active_conf.get("expires_in_seconds") or 0),
        }
    elif cart_explicitly_empty:
        eff_conf_id = None
        eff_preview_total = None
        eff_preview_hash = None
        eff_requires_hv = False
        eff_awaiting = False
        active_order_preview = None

    updates: dict[str, Any] = {
        "user_id": str(user_profile.get("user_id") or state.get("user_id") or ""),
        "conversation_id": str(configurable.get("thread_id") or state.get("conversation_id") or ""),
        "user_profile": user_profile,
        "cart_snapshot": cart_snapshot,
        "known_safe_dishes": known_safe_dishes,
        "past_orders_summary": past_orders_summary,
        "weather_time_context": weather_time_context,
        "active_group_session": active_group_session,
        "active_confirmation_id": eff_conf_id,
        "active_order_preview": active_order_preview,
        "preview_total_inr": eff_preview_total,
        "preview_cart_hash": eff_preview_hash,
        "requires_high_value_reconfirm": eff_requires_hv,
        "awaiting_confirmation": eff_awaiting,
        "turn_tool_steps": 0,
        "tool_rounds": 0,
        "turn_tool_call_counts": {},
        "turn_tool_traces": [],
        "turn_succeeded_tools": [],
        "cart_guard_retried": False,
        "guard_retries": 0,
        "force_final_text": False,
        "turn_usage": {"input_tokens": 0, "output_tokens": 0, "est_cost_usd": 0.0},
        "turn_injections_sanitized": 0,
        "turn_restaurant_conflict": False,
        "gate_blocked": False,
        "approved_place_order_args": None,
        "last_tool_messages": [],
    }

    # Evaluate explicit user confirmation only once per human turn.
    if eff_awaiting and eff_conf_id:
        text = _latest_human_text(state)
        is_neg = bool(_NEGATION_RE.search(text))
        is_aff = bool(_AFFIRMATIVE_RE.search(text)) and not is_neg

        if is_neg:
            updates.update(
                {
                    "active_confirmation_id": None,
                    "active_order_preview": None,
                    "preview_total_inr": None,
                    "preview_cart_hash": None,
                    "awaiting_confirmation": False,
                    "requires_high_value_reconfirm": False,
                    "user_confirmed_preview": False,
                    "user_confirmed_high_value": False,
                }
            )
        elif is_aff:
            needs_hv = eff_requires_hv or (int(eff_preview_total or 0) > HIGH_VALUE_THRESHOLD_INR)
            updates["user_confirmed_preview"] = True
            if needs_hv:
                updates["user_confirmed_high_value"] = True

    return updates
