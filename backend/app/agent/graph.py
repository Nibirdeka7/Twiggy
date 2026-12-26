"""Stateless compiled LangGraph StateGraph for Genie (zero unbounded in-memory checkpointer)."""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agent.nodes.agent_reason import agent_reason
from app.agent.nodes.cart_mutation_guard import cart_mutation_guard
from app.agent.nodes.confirmation_gate import confirmation_gate
from app.agent.nodes.load_context import load_context
from app.agent.nodes.mcp_tool_executor import mcp_tool_executor
from app.agent.nodes.post_tool_sync import post_tool_sync
from app.agent.nodes.routing import route_after_gate, route_after_reason
from app.agent.state import GenieState


def build_genie_graph():
    graph = StateGraph(GenieState)
    graph.add_node("load_context", load_context)
    graph.add_node("agent_reason", agent_reason)
    graph.add_node("cart_mutation_guard", cart_mutation_guard)
    graph.add_node("confirmation_gate", confirmation_gate)
    graph.add_node("mcp_tool_executor", mcp_tool_executor)
    graph.add_node("post_tool_sync", post_tool_sync)

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "agent_reason")
    graph.add_conditional_edges(
        "agent_reason",
        route_after_reason,
        {
            "confirmation_gate": "confirmation_gate",
            "mcp_tool_executor": "mcp_tool_executor",
            "cart_mutation_guard": "cart_mutation_guard",
            "end": END,
        },
    )
    graph.add_edge("cart_mutation_guard", "agent_reason")
    graph.add_conditional_edges(
        "confirmation_gate",
        route_after_gate,
        {
            "agent_reason": "agent_reason",
            "mcp_tool_executor": "mcp_tool_executor",
        },
    )
    graph.add_edge("mcp_tool_executor", "post_tool_sync")
    graph.add_edge("post_tool_sync", "agent_reason")

    # Compiled without MemorySaver so per-request state is GC'd immediately;
    # bounded turns + compact confirmation/memory state live in Neon PostgreSQL.
    return graph.compile()


genie_graph = build_genie_graph()
