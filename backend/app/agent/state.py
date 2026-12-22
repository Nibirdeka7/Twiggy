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
    active_confirmation_id: str | None
    preview_total_inr: int | None
    awaiting_confirmation: bool
    requires_high_value_reconfirm: bool
    user_confirmed_preview: bool
    user_confirmed_high_value: bool
    active_order_id: str | None

    # Refreshed every turn by load_context (never store secrets or sockets here!)
    user_profile: dict[str, Any]
    cart_snapshot: dict[str, Any]
    past_orders_summary: list[dict[str, Any]]
    turn_tool_steps: int
    turn_tool_traces: list[dict[str, Any]]
    turn_usage: dict[str, Any]
    turn_injections_sanitized: int
    gate_blocked: bool
    approved_place_order_args: dict[str, Any] | None
    last_tool_messages: list[dict[str, Any]]
