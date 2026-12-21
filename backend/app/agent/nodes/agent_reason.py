"""agent_reason node: calls AWS Bedrock ChatBedrockConverse with bound MCP tools."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from app.agent.llm import create_llm
from app.agent.prompts.system import build_system_prompt
from app.agent.state import GenieState

MAX_HISTORY_MESSAGES = 16


def _trim_messages(messages: list[BaseMessage], max_count: int = MAX_HISTORY_MESSAGES) -> list[BaseMessage]:
    """Keep the most recent messages starting at a HumanMessage boundary so tool pairs stay intact."""
    if len(messages) <= max_count:
        return messages
    start = len(messages) - max_count
    while start < len(messages) and not isinstance(messages[start], HumanMessage):
        start += 1
    if start >= len(messages):
        # Fallback: find the last HumanMessage in the full list.
        for idx in range(len(messages) - 1, -1, -1):
            if isinstance(messages[idx], HumanMessage):
                return messages[idx:]
        return messages[-max_count:]
    return messages[start:]


async def agent_reason(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    mcp_tools: list[dict[str, Any]] = configurable.get("mcp_tools") or []

    system_prompt = build_system_prompt(
        user_profile=state.get("user_profile") or {},
        cart_snapshot=state.get("cart_snapshot") or {},
    )
    history = _trim_messages(list(state.get("messages") or []))
    prompt_messages: list[BaseMessage] = [SystemMessage(content=system_prompt), *history]

    llm = create_llm()
    runnable = llm.bind_tools(mcp_tools) if mcp_tools else llm
    response = await runnable.ainvoke(prompt_messages)
    return {"messages": [response]}
