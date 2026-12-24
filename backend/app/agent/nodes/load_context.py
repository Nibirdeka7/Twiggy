"""load_context node: refreshes profile, cart, past orders, and evaluates human confirmation turns."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from app.agent.state import GenieState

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

    updates: dict[str, Any] = {
        "user_id": str(user_profile.get("user_id") or state.get("user_id") or ""),
        "conversation_id": str(configurable.get("thread_id") or state.get("conversation_id") or ""),
        "user_profile": user_profile,
        "cart_snapshot": cart_snapshot,
        "past_orders_summary": past_orders_summary,
        "weather_time_context": weather_time_context,
        "active_group_session": active_group_session,
        "turn_tool_steps": 0,
        "turn_tool_traces": [],
        "turn_usage": {"input_tokens": 0, "output_tokens": 0, "est_cost_usd": 0.0},
        "turn_injections_sanitized": 0,
        "turn_restaurant_conflict": False,
        "gate_blocked": False,
        "approved_place_order_args": None,
        "last_tool_messages": [],
    }

    # Evaluate explicit user confirmation only once per human turn.
    if state.get("awaiting_confirmation") and state.get("active_confirmation_id"):
        text = _latest_human_text(state)
        is_neg = bool(_NEGATION_RE.search(text))
        is_aff = bool(_AFFIRMATIVE_RE.search(text)) and not is_neg

        if is_neg:
            updates.update(
                {
                    "active_confirmation_id": None,
                    "preview_total_inr": None,
                    "preview_cart_hash": None,
                    "awaiting_confirmation": False,
                    "requires_high_value_reconfirm": False,
                    "user_confirmed_preview": False,
                    "user_confirmed_high_value": False,
                }
            )
        elif is_aff:
            needs_hv = bool(state.get("requires_high_value_reconfirm")) or (
                int(state.get("preview_total_inr") or 0) > 2000
            )
            if not state.get("user_confirmed_preview"):
                updates["user_confirmed_preview"] = True
            elif needs_hv and not state.get("user_confirmed_high_value"):
                updates["user_confirmed_high_value"] = True

    return updates
