"""Chat history & SSE event schemas for v0.3."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)


class ToolCallTrace(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    status: str = "ok"
    latency_ms: int = 0
    injections_sanitized: int = 0
    error: str | None = None


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    tool_traces: list[dict[str, Any]] = Field(default_factory=list)
    usage_meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ConversationOut(BaseModel):
    conversation_id: str
    title: str
    messages: list[MessageOut] = Field(default_factory=list)
