"""load_context node: refreshes user profile & live cart and resets per-turn tool counters."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agent.state import GenieState


async def load_context(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    user_profile = configurable.get("user_profile") or state.get("user_profile") or {}
    cart_snapshot = configurable.get("cart_snapshot") or state.get("cart_snapshot") or {}
    return {
        "user_id": str(user_profile.get("user_id") or state.get("user_id") or ""),
        "conversation_id": str(configurable.get("thread_id") or state.get("conversation_id") or ""),
        "user_profile": user_profile,
        "cart_snapshot": cart_snapshot,
        "turn_tool_steps": 0,
        "turn_tool_traces": [],
    }
