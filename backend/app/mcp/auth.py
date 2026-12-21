"""ASGI Bearer auth middleware for FastMCP injecting UserContext via ContextVar."""

from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.exceptions import DomainError
from app.db.pool import get_pool
from app.repositories.user_repo import UserRepository
from app.schemas.auth import UserContext
from app.services.auth_service import AuthService

current_user_ctx: ContextVar[UserContext | None] = ContextVar("current_user_ctx", default=None)


def get_mcp_user() -> UserContext:
    user = current_user_ctx.get()
    if user is None:
        raise DomainError("UNAUTHORIZED", "Unauthenticated MCP request.", status_code=401)
    return user


async def _send_json_401(send: Send, message: str) -> None:
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": None,
            "error": {
                "code": -32001,
                "message": message,
            },
        }
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class MCPAuthMiddleware:
    """Authenticate Bearer tokens on /mcp before invoking FastMCP."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path = scope.get("path", "").rstrip("/")
        method = scope.get("method", "").upper()
        if path != "/mcp" or method == "OPTIONS":
            await self._app(scope, receive, send)
            return

        headers: dict[bytes, bytes] = dict(scope.get("headers") or [])
        auth_raw = headers.get(b"authorization", b"").decode("latin-1").strip()
        parts = auth_raw.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            await _send_json_401(send, "Missing or malformed Authorization: Bearer token.")
            return

        raw_token = parts[1].strip()
        auth_service = AuthService(UserRepository(get_pool()))
        try:
            user_ctx = await auth_service.resolve_bearer_token(raw_token)
        except DomainError as exc:
            await _send_json_401(send, exc.message)
            return

        token = current_user_ctx.set(user_ctx)
        try:
            await self._app(scope, receive, send)
        finally:
            current_user_ctx.reset(token)
