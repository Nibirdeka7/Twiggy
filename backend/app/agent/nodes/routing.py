"""Pure conditional routing functions for Genie v0.1 StateGraph."""

from __future__ import annotations

from langchain_core.messages import AIMessage

from app.agent.state import GenieState

MAX_TOOL_STEPS = 5


def route_after_reason(state: GenieState) -> str:
    """Route to mcp_tool_executor if the LLM requested tools and step cap is not reached."""
    messages = state.get("messages") or []
    if not messages:
        return "end"
    last = messages[-1]
    if not isinstance(last, AIMessage) or not last.tool_calls:
        return "end"
    if int(state.get("turn_tool_steps") or 0) >= MAX_TOOL_STEPS:
        return "end"
    return "mcp_tool_executor"
