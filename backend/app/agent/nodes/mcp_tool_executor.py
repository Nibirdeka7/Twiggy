"""mcp_tool_executor node: executes read-only tools concurrently and mutating tools sequentially."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agent.client.mcp_client import MCPSessionClient, call_mcp_tool
from app.agent.nodes.routing import MAX_TOOL_STEPS
from app.agent.state import GenieState

perf_logger = logging.getLogger("twiggy.perf")

READ_ONLY_TOOLS = frozenset({"search_restaurants", "get_menu", "view_cart", "track_order"})


async def _run_single_tool(
    *,
    tc: dict[str, Any],
    bearer_token: str,
    mcp_session: MCPSessionClient | None,
    approved_place_order_args: dict[str, Any] | None,
    sse_emit: Callable[[str, dict[str, Any]], None] | None,
) -> dict[str, Any]:
    name = tc["name"]
    args = dict(tc.get("args") or {})
    call_id = tc.get("id") or name

    if name == "place_order" and approved_place_order_args:
        args["confirmation_id"] = approved_place_order_args["confirmation_id"]
        if approved_place_order_args.get("confirm_high_value"):
            args["confirm_high_value"] = True

    if sse_emit is not None:
        sse_emit("tool_start", {"tool": name, "args": args})

    started = time.perf_counter()
    error_text: str | None = None
    try:
        if mcp_session is not None:
            content, is_error = await mcp_session.call_tool(name, args)
        else:
            content, is_error = await call_mcp_tool(bearer_token, name, args)
        status = "blocked" if is_error else "ok"
        if is_error:
            error_text = content
    except Exception as exc:  # noqa: BLE001
        content = json.dumps({"error": str(exc)})
        status = "error"
        error_text = str(exc)

    mcp_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info(
        "[perf] tool_executor tool=%s mcp_ms=%d reused_session=%s status=%s",
        name,
        mcp_ms,
        mcp_session is not None,
        status,
    )
    return {
        "call_id": call_id,
        "name": name,
        "args": args,
        "content": content,
        "status": status,
        "latency_ms": mcp_ms,
        "error": error_text,
    }


async def mcp_tool_executor(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    bearer_token: str = configurable.get("bearer_token") or ""
    mcp_session: MCPSessionClient | None = configurable.get("mcp_session")
    sse_emit: Callable[[str, dict[str, Any]], None] | None = configurable.get("sse_emit")
    approved_args = state.get("approved_place_order_args")

    messages = list(state.get("messages") or [])
    last_msg = messages[-1] if messages else None
    tool_calls = list(last_msg.tool_calls) if isinstance(last_msg, AIMessage) else []

    steps = int(state.get("turn_tool_steps") or 0)
    remaining = max(0, MAX_TOOL_STEPS - steps)
    allowed_calls = tool_calls[:remaining]
    skipped_calls = tool_calls[remaining:]

    read_calls = [tc for tc in allowed_calls if tc["name"] in READ_ONLY_TOOLS]
    write_calls = [tc for tc in allowed_calls if tc["name"] not in READ_ONLY_TOOLS]

    results_by_id: dict[str, dict[str, Any]] = {}

    if read_calls:
        read_results = await asyncio.gather(
            *[
                _run_single_tool(
                    tc=tc,
                    bearer_token=bearer_token,
                    mcp_session=mcp_session,
                    approved_place_order_args=approved_args,
                    sse_emit=sse_emit,
                )
                for tc in read_calls
            ]
        )
        for res in read_results:
            results_by_id[res["call_id"]] = res

    for tc in write_calls:
        res = await _run_single_tool(
            tc=tc,
            bearer_token=bearer_token,
            mcp_session=mcp_session,
            approved_place_order_args=approved_args,
            sse_emit=sse_emit,
        )
        results_by_id[res["call_id"]] = res

    ordered_results: list[dict[str, Any]] = []
    tool_messages: list[ToolMessage] = []
    for tc in allowed_calls:
        call_id = tc.get("id") or tc["name"]
        res = results_by_id[call_id]
        ordered_results.append(res)
        tool_messages.append(
            ToolMessage(content=res["content"], tool_call_id=res["call_id"], name=res["name"])
        )

    for tc in skipped_calls:
        call_id = tc.get("id") or tc["name"]
        msg = json.dumps({"error": f"Tool step limit ({MAX_TOOL_STEPS}) reached for this turn."})
        tool_messages.append(ToolMessage(content=msg, tool_call_id=call_id, name=tc["name"]))

    return {
        "messages": tool_messages,
        "turn_tool_steps": steps + len(ordered_results),
        "last_tool_messages": ordered_results,
    }
