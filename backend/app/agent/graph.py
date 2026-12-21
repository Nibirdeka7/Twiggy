"""Compiled LangGraph StateGraph for Genie v0.1 with MemorySaver checkpointer."""

from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agent.nodes.agent_reason import agent_reason
from app.agent.nodes.load_context import load_context
from app.agent.nodes.mcp_tool_executor import mcp_tool_executor
from app.agent.nodes.routing import route_after_reason
from app.agent.state import GenieState


def build_genie_graph():
    graph = StateGraph(GenieState)
    graph.add_node("load_context", load_context)
    graph.add_node("agent_reason", agent_reason)
    graph.add_node("mcp_tool_executor", mcp_tool_executor)

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "agent_reason")
    graph.add_conditional_edges(
        "agent_reason",
        route_after_reason,
        {
            "mcp_tool_executor": "mcp_tool_executor",
            "end": END,
        },
    )
    graph.add_edge("mcp_tool_executor", "agent_reason")

    return graph.compile(checkpointer=MemorySaver())


genie_graph = build_genie_graph()
