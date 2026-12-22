"""Official Python MCP SDK (v2) Streamable HTTP client with per-turn session reuse."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.core.config import get_settings

perf_logger = logging.getLogger("twiggy.perf")


def _to_tool_def(tool: Any) -> dict[str, Any]:
    schema = dict(
        getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
    )
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or tool.name,
            "parameters": schema,
        },
    }


def _extract_result_text(result: Any) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text is not None:
            parts.append(text)
    if parts:
        return "\n".join(parts)
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return json.dumps(structured)
    return "{}"


class MCPSessionClient:
    """Reusable MCP ClientSession kept open for the duration of a single chat turn."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session

    async def list_tools(self) -> list[dict[str, Any]]:
        started = time.perf_counter()
        listed = await self._session.list_tools()
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_client op=list_tools mcp_ms=%d count=%d", elapsed_ms, len(listed.tools))
        return [_to_tool_def(t) for t in listed.tools]

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, bool]:
        started = time.perf_counter()
        result = await self._session.call_tool(tool_name, arguments=arguments or {})
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        is_error = bool(getattr(result, "is_error", getattr(result, "isError", False)))
        perf_logger.info(
            "[perf] mcp_client tool=%s mcp_ms=%d is_error=%s",
            tool_name,
            elapsed_ms,
            is_error,
        )
        return _extract_result_text(result), is_error


@asynccontextmanager
async def open_mcp_session(bearer_token: str) -> AsyncIterator[MCPSessionClient]:
    """Open and initialize a single Streamable HTTP MCP session for reuse within a turn."""
    url = get_settings().mcp_internal_url
    headers = {"Authorization": f"Bearer {bearer_token}"}
    started = time.perf_counter()
    async with create_mcp_http_client(
        headers=headers, timeout=httpx2.Timeout(20.0, read=60.0)
    ) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                init_ms = int((time.perf_counter() - started) * 1000)
                perf_logger.info("[perf] mcp_client op=session_init mcp_ms=%d", init_ms)
                yield MCPSessionClient(session)


async def list_mcp_tools(bearer_token: str) -> list[dict[str, Any]]:
    """One-shot helper to discover tools from /mcp."""
    async with open_mcp_session(bearer_token) as client:
        return await client.list_tools()


async def call_mcp_tool(
    bearer_token: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[str, bool]:
    """One-shot helper to invoke a single tool on /mcp."""
    async with open_mcp_session(bearer_token) as client:
        return await client.call_tool(tool_name, arguments)
