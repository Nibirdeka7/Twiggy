"""Typed LangGraph state for Genie v0.1 (never stores bearer_token)."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class GenieState(TypedDict, total=False):
    # Persisted across turns in MemorySaver checkpointer keyed by conversation_id
    messages: Annotated[list[BaseMessage], add_messages]
    user_id: str
    conversation_id: str

    # Refreshed on every turn by load_context (never store secrets here!)
    user_profile: dict[str, Any]
    cart_snapshot: dict[str, Any]
    turn_tool_steps: int
    turn_tool_traces: list[dict[str, Any]]
