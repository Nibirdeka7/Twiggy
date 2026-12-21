"""Plain JSON chat endpoint (POST /api/chat) backed by LangGraph + MCP client."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.client.mcp_client import list_mcp_tools
from app.agent.graph import genie_graph
from app.api.deps import get_bearer_token, get_cart_service, get_current_user
from app.core.exceptions import DomainError
from app.schemas.auth import UserContext
from app.schemas.chat import ChatRequest, ChatResponse, ToolCallTrace
from app.services.cart_service import CartService

router = APIRouter(prefix="/api", tags=["chat"])


def _extract_reply_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return str(content).strip()


@router.post("/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    user: UserContext = Depends(get_current_user),
    bearer_token: str = Depends(get_bearer_token),
    cart_service: CartService = Depends(get_cart_service),
) -> ChatResponse:
    conversation_id = body.conversation_id or str(uuid.uuid4())
    initial_cart = await cart_service.view_cart(user)

    try:
        mcp_tools = await list_mcp_tools(bearer_token)
    except Exception as exc:  # noqa: BLE001
        raise DomainError(
            code="MCP_CONNECTION_FAILED",
            message=f"Failed to connect to internal MCP server: {exc}",
            status_code=502,
        ) from exc

    config = {
        "configurable": {
            "thread_id": conversation_id,
            "bearer_token": bearer_token,
            "user_profile": user.model_dump(),
            "cart_snapshot": initial_cart.model_dump(),
            "mcp_tools": mcp_tools,
        }
    }

    try:
        result = await genie_graph.ainvoke(
            {"messages": [HumanMessage(content=body.message)]},
            config=config,
        )
    except Exception as exc:  # noqa: BLE001
        raise DomainError(
            code="AGENT_ERROR",
            message=f"Genie failed to respond: {exc}",
            status_code=502,
        ) from exc

    messages = result.get("messages") or []
    reply = ""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            text = _extract_reply_text(msg.content)
            if text:
                reply = text
                break
    if not reply:
        reply = "I hit the tool step limit before finishing. Please try refining your request."

    traces = [ToolCallTrace(**t) for t in (result.get("turn_tool_traces") or [])]
    updated_cart = await cart_service.view_cart(user)

    return ChatResponse(
        conversation_id=conversation_id,
        reply=reply,
        tool_calls=traces,
        cart=updated_cart,
    )
