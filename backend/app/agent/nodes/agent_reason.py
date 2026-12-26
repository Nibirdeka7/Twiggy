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
from app.agent.nodes.action_grounding_guard import (
    FAIL_CLOSED_MESSAGES,
    MAX_GUARD_RETRIES,
    evaluate_action_grounding,
)
from app.agent.prompts.builder import build_system_prompt_parts
from app.agent.state import GenieState
from app.agent.utils.thinking_filter import StreamingThinkingFilter, strip_thinking_tags
from app.core.config import get_settings
from app.core.pricing import estimate_bedrock_cost_usd

MAX_HISTORY_MESSAGES = 16
MAX_HUMAN_TURNS = 6


def _trim_messages(messages: list[BaseMessage], max_human_turns: int = MAX_HUMAN_TURNS) -> list[BaseMessage]:
    """Keep the latest `max_human_turns` human turns, sliced strictly on a HumanMessage boundary."""
    human_indices = [idx for idx, msg in enumerate(messages) if isinstance(msg, HumanMessage)]
    if len(human_indices) <= max_human_turns:
        return messages
    start = human_indices[-max_human_turns]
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


def compact_prior_tool_messages(
    messages: list[BaseMessage],
    *,
    keep_recent_human_turns: int = 2,
) -> list[BaseMessage]:
    """Keep ToolMessages from the current AND immediately preceding human turn verbatim; compact older turns."""
    human_indices = [idx for idx, msg in enumerate(messages) if isinstance(msg, HumanMessage)]
    if len(human_indices) <= keep_recent_human_turns:
        return messages
    cutoff_idx = human_indices[-keep_recent_human_turns]

    compacted: list[BaseMessage] = []
    for idx, msg in enumerate(messages):
        if idx < cutoff_idx and isinstance(msg, ToolMessage):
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
        "active_order_preview": state.get("active_order_preview"),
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
            total_val = prompt_cart.get("total_inr") or state.get("preview_total_inr") or 0
            prompt_cart["high_value_warning"] = (
                f"Total ₹{total_val} exceeds the ₹2,000 high-value threshold. "
                "Order preview is active; ask the user to confirm once to place this order."
            )

    static_part, dynamic_part = build_system_prompt_parts(
        user_profile=state.get("user_profile") or {},
        cart_snapshot=prompt_cart,
        past_orders_summary=state.get("past_orders_summary") or [],
        working_memory=working_memory,
        active_order_preview=state.get("active_order_preview"),
        last_completed_order_summary=state.get("last_completed_order_summary"),
        weather_time_context=state.get("weather_time_context"),
        active_group_session=state.get("active_group_session"),
    )
    force_final_text = bool(state.get("force_final_text"))
    if force_final_text:
        dynamic_part += (
            "\n\n[TOOL LIMIT REACHED]: Do NOT call any more tools. "
            "Write a concise final reply summarizing what succeeded so far and clearly noting any next step."
        )
    history = compact_prior_tool_messages(_trim_messages(list(state.get("messages") or [])))
    cached_system = SystemMessage(
        content=[
            {"type": "text", "text": static_part},
            {"cachePoint": {"type": "default"}},
            {"type": "text", "text": dynamic_part},
        ]
    )
    fallback_system = SystemMessage(content=f"{static_part}\n{dynamic_part}")

    llm = create_llm()
    runnable = llm.bind_tools(mcp_tools) if (mcp_tools and not force_final_text) else llm

    thinking_filter = StreamingThinkingFilter()
    merged: Any = None
    # Always buffer text during astream so intermediate ReAct narration on tool_calls turns
    # and hallucinated drafts caught by cart_mutation_guard are NEVER streamed to the user.
    buffered_chunks: list[str] = []
    try:
        async for chunk in runnable.astream([cached_system, *history]):
            merged = chunk if merged is None else merged + chunk
            raw_delta = _extract_text_delta(getattr(chunk, "content", ""))
            if raw_delta:
                clean_delta = thinking_filter.feed(raw_delta)
                if clean_delta:
                    buffered_chunks.append(clean_delta)
    except Exception as exc:  # noqa: BLE001
        err_lower = str(exc).lower()
        if "cachepoint" in err_lower or "cache point" in err_lower or "prompt caching" in err_lower:
            thinking_filter = StreamingThinkingFilter()
            merged = None
            buffered_chunks.clear()
            async for chunk in runnable.astream([fallback_system, *history]):
                merged = chunk if merged is None else merged + chunk
                raw_delta = _extract_text_delta(getattr(chunk, "content", ""))
                if raw_delta:
                    clean_delta = thinking_filter.feed(raw_delta)
                    if clean_delta:
                        buffered_chunks.append(clean_delta)
        else:
            raise

    tail = thinking_filter.flush()
    if tail:
        buffered_chunks.append(tail)

    if merged is None:
        ai_message = AIMessage(content="")
        usage_meta: dict[str, Any] = {}
    else:
        usage_meta = dict(getattr(merged, "usage_metadata", None) or {})
        clean_content = _strip_thinking_from_content(getattr(merged, "content", ""))
        tool_calls = list(getattr(merged, "tool_calls", None) or [])
        ai_message = AIMessage(
            content=clean_content,
            tool_calls=tool_calls,
            id=getattr(merged, "id", None),
            usage_metadata=usage_meta or None,
        )

    # Emit SSE tokens ONLY for the final text-only AIMessage (no tool_calls).
    # Enforce fail-closed replacement ONLY for fake_order_placement after retry exhaustion;
    # never overwrite normal search/clarifying/cart replies with canned errors.
    if not ai_message.tool_calls:
        draft_text = strip_thinking_tags("".join(buffered_chunks))
        violation_rule, _ = evaluate_action_grounding(state, draft_reply=draft_text)
        retries_used = int(state.get("guard_retries") or 0)
        if violation_rule is not None and retries_used < MAX_GUARD_RETRIES:
            pass
        elif violation_rule in FAIL_CLOSED_MESSAGES and retries_used >= MAX_GUARD_RETRIES:
            safe_text = FAIL_CLOSED_MESSAGES[violation_rule]
            ai_message = AIMessage(
                content=safe_text,
                id=ai_message.id,
                usage_metadata=ai_message.usage_metadata,
            )
            if sse_emit is not None:
                sse_emit("token", {"delta": safe_text})
        elif draft_text and sse_emit is not None:
            sse_emit("token", {"delta": draft_text})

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
