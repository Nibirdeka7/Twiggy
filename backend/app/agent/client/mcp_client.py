"""Resilient Streamable HTTP JSON-RPC 2.0 MCP client for stateless FastMCP (/mcp)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.config import get_settings

perf_logger = logging.getLogger("twiggy.perf")

_TRANSIENT_STATUSES = {502, 503, 504}
_MAX_RETRIES = 2

_tools_cache: list[dict[str, Any]] | None = None


def clear_tools_cache() -> None:
    """Clear the cached static MCP tools/list schemas (useful for tests)."""
    global _tools_cache
    _tools_cache = None


def _to_tool_def(tool: dict[str, Any]) -> dict[str, Any]:
    schema = dict(tool.get("inputSchema") or tool.get("input_schema") or {})
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    name = str(tool.get("name") or "")
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": str(tool.get("description") or name),
            "parameters": schema,
        },
    }


def _extract_result_text(result: dict[str, Any]) -> str:
    parts: list[str] = []
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("text") is not None:
            parts.append(str(block["text"]))
    if parts:
        return "\n".join(parts)
    structured = result.get("structuredContent")
    if structured is None:
        structured = result.get("structured_content")
    if structured is not None:
        return json.dumps(structured)
    return "{}"


def _parse_jsonrpc_body(resp: httpx.Response, expected_id: str) -> dict[str, Any]:
    """Parse either application/json or text/event-stream JSON-RPC response payloads."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" not in ctype:
        data = resp.json()
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and str(item.get("id")) == expected_id:
                    return item
            return data[0] if data else {}
        return data if isinstance(data, dict) else {}

    # Parse SSE stream blocks for the matching JSON-RPC id
    text = resp.text
    last_obj: dict[str, Any] = {}
    for block in text.split("\n\n"):
        data_lines = [
            line[5:].strip()
            for line in block.splitlines()
            if line.startswith("data:")
        ]
        if not data_lines:
            continue
        raw = "\n".join(data_lines)
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            last_obj = obj
            if str(obj.get("id")) == expected_id:
                return obj
    return last_obj


class MCPSessionClient:
    """Reusable stateless Streamable HTTP JSON-RPC client without fragile anyio TaskGroups."""

    def __init__(self, http_client: httpx.AsyncClient, url: str, bearer_token: str) -> None:
        self._client = http_client
        self._url = url
        self._bearer_token = bearer_token
        self._protocol_version: str = "2025-03-26"
        self._session_id: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._bearer_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "mcp-protocol-version": self._protocol_version,
        }
        if self._session_id:
            headers["mcp-session-id"] = self._session_id
        return headers

    async def _post_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        is_notification: bool = False,
    ) -> dict[str, Any]:
        req_id = None if is_notification else uuid.uuid4().hex
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if req_id is not None:
            payload["id"] = req_id
        if params is not None:
            payload["params"] = params

        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                resp = await self._client.post(
                    self._url,
                    headers=self._headers(),
                    json=payload,
                )
                if resp.status_code in _TRANSIENT_STATUSES and attempt < _MAX_RETRIES:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"MCP HTTP {resp.status_code}: {resp.text[:300]}")

                sid = resp.headers.get("mcp-session-id")
                if sid:
                    self._session_id = sid

                if is_notification or resp.status_code == 202 or not resp.content:
                    return {}

                msg = _parse_jsonrpc_body(resp, req_id or "")
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    raise RuntimeError(f"MCP JSON-RPC error: {err}")
                return msg.get("result") or {}
            except (httpx.ReadError, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                last_exc = exc
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                raise
        raise last_exc or RuntimeError("MCP request failed")

    async def initialize(self) -> None:
        started = time.perf_counter()
        result = await self._post_rpc(
            "initialize",
            {
                "protocolVersion": self._protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "twiggy-genie-agent", "version": "0.3.2"},
            },
        )
        negotiated = result.get("protocolVersion")
        if isinstance(negotiated, str) and negotiated:
            self._protocol_version = negotiated
        await self._post_rpc("notifications/initialized", is_notification=True)
        init_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_client op=session_init mcp_ms=%d", init_ms)

    async def list_tools(self) -> list[dict[str, Any]]:
        global _tools_cache
        if _tools_cache is not None:
            return list(_tools_cache)
        started = time.perf_counter()
        result = await self._post_rpc("tools/list", {})
        tools = result.get("tools") or []
        parsed = [_to_tool_def(t) for t in tools]
        if parsed:
            _tools_cache = parsed
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info(
            "[perf] mcp_client op=list_tools mcp_ms=%d count=%d cached=false",
            elapsed_ms,
            len(tools),
        )
        return list(parsed)

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, bool]:
        started = time.perf_counter()
        result = await self._post_rpc(
            "tools/call",
            {"name": tool_name, "arguments": arguments or {}},
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        is_error = bool(result.get("isError", result.get("is_error", False)))
        perf_logger.info(
            "[perf] mcp_client tool=%s mcp_ms=%d is_error=%s",
            tool_name,
            elapsed_ms,
            is_error,
        )
        return _extract_result_text(result), is_error


@asynccontextmanager
async def open_mcp_session(bearer_token: str) -> AsyncIterator[MCPSessionClient]:
    """Open a reusable HTTP client for all MCP JSON-RPC calls within a single turn."""
    url = get_settings().mcp_internal_url
    async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=10.0)) as http_client:
        client = MCPSessionClient(http_client, url, bearer_token)
        await client.initialize()
        yield client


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
