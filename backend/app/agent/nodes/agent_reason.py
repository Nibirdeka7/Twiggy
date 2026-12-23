"""agent_reason node: streams Bedrock Converse with thinking-tag stripping & prior ToolMessage compaction."""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig

from app.agent.llm import create_llm
from app.agent.prompts.builder import build_system_prompt
from app.agent.state import GenieState
from app.agent.utils.thinking_filter import StreamingThinkingFilter, strip_thinking_tags
from app.core.config import get_settings
from app.core.pricing import estimate_bedrock_cost_usd

MAX_HISTORY_MESSAGES = 16


def _trim_messages(messages: list[BaseMessage], max_count: int = MAX_HISTORY_MESSAGES) -> list[BaseMessage]:
    """Keep the most recent messages starting at a HumanMessage boundary so tool pairs stay intact."""
    if len(messages) <= max_count:
        return messages
    start = len(messages) - max_count
    while start < len(messages) and not isinstance(messages[start], HumanMessage):
        start += 1
    if start >= len(messages):
        for idx in range(len(messages) - 1, -1, -1):
            if isinstance(messages[idx], HumanMessage):
                return messages[idx:]
        return messages[-max_count:]
    return messages[start:]


def _summarize_tool_payload(name: str, raw_content: Any) -> str:
    text = raw_content if isinstance(raw_content, str) else json.dumps(raw_content, default=str)
    if len(text) <= 140:
        return text
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return f"[prior {name}] {text[:100]}..."
    if not isinstance(data, dict):
        return f"[prior {name}] completed"
    if "error" in data:
        return f"[prior {name}] error: {str(data['error'])[:120]}"

    if name == "search_restaurants":
        rests = data.get("restaurants") or []
        ids = ", ".join(str(r.get("id")) for r in rests[:4] if isinstance(r, dict))
        return f"[prior search_restaurants] {len(rests)} results ({ids})"
    if name == "get_menu":
        rest = data.get("restaurant") or {}
        dishes = data.get("safe_dishes") or []
        return (
            f"[prior get_menu] {rest.get('id', '?')}: {len(dishes)} safe dishes, "
            f"{data.get('blocked_count', 0)} blocked"
        )
    if name == "add_to_cart":
        cart = data.get("cart") or {}
        items = cart.get("items") or []
        return f"[prior add_to_cart] {len(items)} items, total ₹{cart.get('total_inr', 0)}"
    if name == "view_cart":
        if data.get("is_empty"):
            return "[prior view_cart] empty"
        items = data.get("items") or []
        return f"[prior view_cart] {len(items)} items, total ₹{data.get('total_inr', 0)}"
    if name == "preview_order":
        return (
            f"[prior preview_order] {data.get('confirmation_id', '?')} "
            f"total ₹{data.get('total_inr', 0)}"
        )
    if name == "place_order":
        return (
            f"[prior place_order] order {data.get('order_id', '?')} "
            f"status={data.get('status', '?')} total ₹{data.get('total_inr', 0)}"
        )
    if name == "track_order":
        return f"[prior track_order] order {data.get('order_id', '?')} status={data.get('status', '?')}"
    if name == "cancel_order":
        return f"[prior cancel_order] order {data.get('order_id', '?')} status={data.get('status', '?')}"
    return f"[prior {name}] ok"


def compact_prior_tool_messages(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Keep current turn's ToolMessages verbatim; replace prior turns' with 1-line summaries."""
    last_human_idx = -1
    for idx, msg in enumerate(messages):
        if isinstance(msg, HumanMessage):
            last_human_idx = idx
    if last_human_idx <= 0:
        return messages

    compacted: list[BaseMessage] = []
    for idx, msg in enumerate(messages):
        if idx < last_human_idx and isinstance(msg, ToolMessage):
            tool_name = msg.name or "tool"
            summary = _summarize_tool_payload(tool_name, msg.content)
            compacted.append(
                ToolMessage(
                    content=summary,
                    tool_call_id=msg.tool_call_id,
                    name=tool_name,
                )
            )
        else:
            compacted.append(msg)
    return compacted


def _extract_text_delta(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if text:
                    parts.append(str(text))
        return "".join(parts)
    return ""


def _strip_thinking_from_content(content: Any) -> Any:
    if isinstance(content, str):
        return strip_thinking_tags(content)
    if isinstance(content, list):
        cleaned_blocks: list[Any] = []
        for block in content:
            if isinstance(block, str):
                s = strip_thinking_tags(block)
                if s:
                    cleaned_blocks.append(s)
            elif isinstance(block, dict) and block.get("type") == "text":
                s = strip_thinking_tags(str(block.get("text") or ""))
                if s:
                    cleaned_blocks.append({**block, "text": s})
            else:
                cleaned_blocks.append(block)
        return cleaned_blocks
    return content


async def agent_reason(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    configurable = config.get("configurable") or {}
    mcp_tools: list[dict[str, Any]] = configurable.get("mcp_tools") or []
    sse_emit: Callable[[str, dict[str, Any]], None] | None = configurable.get("sse_emit")

    working_memory = {
        "selected_restaurant_id": state.get("selected_restaurant_id"),
        "last_added_dish_id": state.get("last_added_dish_id"),
        "last_shown_restaurants": (state.get("last_shown_restaurants") or [])[:8],
        "last_shown_dishes": (state.get("last_shown_dishes") or [])[:15],
        "active_confirmation_id": state.get("active_confirmation_id"),
        "preview_total_inr": state.get("preview_total_inr"),
        "awaiting_confirmation": bool(state.get("awaiting_confirmation")),
        "requires_high_value_reconfirm": bool(state.get("requires_high_value_reconfirm")),
        "user_confirmed_preview": bool(state.get("user_confirmed_preview")),
        "user_confirmed_high_value": bool(state.get("user_confirmed_high_value")),
        "active_order_id": state.get("active_order_id"),
    }

    prompt_cart = dict(state.get("cart_snapshot") or {})
    if state.get("active_confirmation_id") and state.get("awaiting_confirmation"):
        if prompt_cart.get("requires_high_value_reconfirm"):
            prompt_cart["high_value_warning"] = (
                f"HIGH-VALUE ORDER (>₹2,000): Total is ₹{prompt_cart.get('total_inr', 0)}. "
                "Preview confirmation is ALREADY active; do NOT call preview_order again unless the cart changes."
            )

    system_prompt = build_system_prompt(
        user_profile=state.get("user_profile") or {},
        cart_snapshot=prompt_cart,
        past_orders_summary=state.get("past_orders_summary") or [],
        working_memory=working_memory,
        weather_time_context=state.get("weather_time_context"),
        active_group_session=state.get("active_group_session"),
    )
    history = compact_prior_tool_messages(_trim_messages(list(state.get("messages") or [])))
    prompt_messages: list[BaseMessage] = [SystemMessage(content=system_prompt), *history]

    llm = create_llm()
    runnable = llm.bind_tools(mcp_tools) if mcp_tools else llm

    thinking_filter = StreamingThinkingFilter()
    merged: Any = None
    async for chunk in runnable.astream(prompt_messages):
        merged = chunk if merged is None else merged + chunk
        raw_delta = _extract_text_delta(getattr(chunk, "content", ""))
        if raw_delta:
            clean_delta = thinking_filter.feed(raw_delta)
            if clean_delta and sse_emit is not None:
                sse_emit("token", {"delta": clean_delta})

    tail = thinking_filter.flush()
    if tail and sse_emit is not None:
        sse_emit("token", {"delta": tail})

    if merged is None:
        ai_message = AIMessage(content="")
        usage_meta: dict[str, Any] = {}
    else:
        usage_meta = dict(getattr(merged, "usage_metadata", None) or {})
        clean_content = _strip_thinking_from_content(getattr(merged, "content", ""))
        ai_message = AIMessage(
            content=clean_content,
            tool_calls=list(getattr(merged, "tool_calls", None) or []),
            id=getattr(merged, "id", None),
            usage_metadata=usage_meta or None,
        )

    prev_usage = dict(state.get("turn_usage") or {})
    in_tok = int(prev_usage.get("input_tokens") or 0) + int(usage_meta.get("input_tokens") or 0)
    out_tok = int(prev_usage.get("output_tokens") or 0) + int(usage_meta.get("output_tokens") or 0)
    cost = estimate_bedrock_cost_usd(get_settings().bedrock_model_id, in_tok, out_tok)

    return {
        "messages": [ai_message],
        "turn_usage": {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "est_cost_usd": cost,
        },
    }
