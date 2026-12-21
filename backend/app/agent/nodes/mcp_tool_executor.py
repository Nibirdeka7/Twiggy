"""mcp_tool_executor node: invokes tools on /mcp via the authenticated Python MCP client."""

from __future__ import annotations

import json
import time
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agent.client.mcp_client import call_mcp_tool
from app.agent.state import GenieState


async def mcp_tool_executor(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    bearer_token: str = configurable.get("bearer_token") or ""

    messages = list(state.get("messages") or [])
    last_msg = messages[-1] if messages else None
    tool_calls = last_msg.tool_calls if isinstance(last_msg, AIMessage) else []

    traces = list(state.get("turn_tool_traces") or [])
    steps = int(state.get("turn_tool_steps") or 0)
    tool_messages: list[ToolMessage] = []

    for tc in tool_calls:
        name = tc["name"]
        args = tc.get("args") or {}
        call_id = tc.get("id") or name

        started = time.perf_counter()
        try:
            content, is_error = await call_mcp_tool(bearer_token, name, args)
            status = "blocked" if is_error else "ok"
        except Exception as exc:  # noqa: BLE001
            content = json.dumps({"error": str(exc)})
            status = "error"
        latency_ms = int((time.perf_counter() - started) * 1000)

        traces.append(
            {
                "name": name,
                "args": args,
                "status": status,
                "latency_ms": latency_ms,
            }
        )
        steps += 1
        tool_messages.append(
            ToolMessage(
                content=content,
                tool_call_id=call_id,
                name=name,
            )
        )

    return {
        "messages": tool_messages,
        "turn_tool_steps": steps,
        "turn_tool_traces": traces,
    }
