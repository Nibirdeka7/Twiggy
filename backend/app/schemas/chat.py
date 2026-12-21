"""Plain JSON chat schemas for v0.1."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.schemas.cart import CartOut


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)


class ToolCallTrace(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    status: str = "ok"
    latency_ms: int = 0


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
    cart: CartOut
