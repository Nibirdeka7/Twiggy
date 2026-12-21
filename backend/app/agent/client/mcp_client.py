"""Official Python MCP SDK (v2) Streamable HTTP client calling /mcp with Bearer auth."""

from __future__ import annotations

import json
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.core.config import get_settings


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


async def list_mcp_tools(bearer_token: str) -> list[dict[str, Any]]:
    """Discover tools from the MCP server using the authenticated user's Bearer token."""
    url = get_settings().mcp_internal_url
    headers = {"Authorization": f"Bearer {bearer_token}"}
    async with create_mcp_http_client(
        headers=headers, timeout=httpx2.Timeout(15.0, read=60.0)
    ) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                return [_to_tool_def(t) for t in listed.tools]


async def call_mcp_tool(
    bearer_token: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[str, bool]:
    """Invoke a single tool on /mcp with the user's Bearer token. Returns (text, is_error)."""
    url = get_settings().mcp_internal_url
    headers = {"Authorization": f"Bearer {bearer_token}"}
    async with create_mcp_http_client(
        headers=headers, timeout=httpx2.Timeout(20.0, read=60.0)
    ) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments=arguments or {})
                is_error = bool(
                    getattr(result, "is_error", getattr(result, "isError", False))
                )
                return _extract_result_text(result), is_error
