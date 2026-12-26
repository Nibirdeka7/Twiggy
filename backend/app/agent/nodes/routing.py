"""Pure conditional routing functions for Genie v0.3 StateGraph."""

from __future__ import annotations

from langchain_core.messages import AIMessage

from app.agent.nodes.cart_mutation_guard import (
    MAX_GUARD_RETRIES,
    should_trigger_cart_mutation_guard,
)
from app.agent.state import GenieState

MAX_TOOL_STEPS = 12
MAX_TOOL_ROUNDS = 6


def route_after_reason(state: GenieState) -> str:
    """Route after Bedrock reasoning: gate place_order, execute tools, guard cart edits, or end turn."""
    messages = state.get("messages") or []
    if not messages:
        return "end"
    last = messages[-1]
    if not isinstance(last, AIMessage):
        return "end"
    if state.get("force_final_text"):
        return "end"
    if not last.tool_calls:
        if int(state.get("guard_retries") or 0) >= MAX_GUARD_RETRIES:
            return "end"
        if should_trigger_cart_mutation_guard(state):
            return "cart_mutation_guard"
        return "end"
    if int(state.get("tool_rounds") or 0) >= MAX_TOOL_ROUNDS:
        return "end"
    if int(state.get("turn_tool_steps") or 0) >= MAX_TOOL_STEPS:
        return "end"
    if any(tc.get("name") == "place_order" for tc in last.tool_calls):
        return "confirmation_gate"
    return "mcp_tool_executor"


def route_after_gate(state: GenieState) -> str:
    """Route blocked place_order back to agent_reason, else execute via MCP."""
    if state.get("gate_blocked"):
        return "agent_reason"
    return "mcp_tool_executor"
