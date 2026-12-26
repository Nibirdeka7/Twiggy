"""Typed LangGraph state for Genie v0.3 (never stores bearer_token or live handles)."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class GenieState(TypedDict, total=False):
    # Persisted across turns in MemorySaver keyed by conversation_id
    messages: Annotated[list[BaseMessage], add_messages]
    user_id: str
    conversation_id: str
    selected_restaurant_id: str | None
    last_added_dish_id: str | None
    last_shown_restaurants: list[dict[str, Any]]
    last_shown_dishes: list[dict[str, Any]]
    known_safe_dishes: dict[str, list[str]]
    active_confirmation_id: str | None
    active_order_preview: dict[str, Any] | None
    last_completed_order_summary: str | None
    preview_total_inr: int | None
    preview_cart_hash: str | None
    awaiting_confirmation: bool
    requires_high_value_reconfirm: bool
    user_confirmed_preview: bool
    user_confirmed_high_value: bool
    active_order_id: str | None

    # Refreshed every turn by load_context (never store secrets or sockets here!)
    user_profile: dict[str, Any]
    cart_snapshot: dict[str, Any]
    past_orders_summary: list[dict[str, Any]]
    weather_time_context: dict[str, Any] | None
    active_group_session: dict[str, Any] | None
    turn_tool_steps: int
    tool_rounds: int
    turn_tool_call_counts: dict[str, int]
    turn_tool_traces: list[dict[str, Any]]
    turn_succeeded_tools: list[str]
    cart_guard_retried: bool
    guard_retries: int
    force_final_text: bool
    turn_usage: dict[str, Any]
    turn_injections_sanitized: int
    turn_restaurant_conflict: bool
    gate_blocked: bool
    approved_place_order_args: dict[str, Any] | None
    last_tool_messages: list[dict[str, Any]]
