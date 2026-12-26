"""Deterministic post-LLM guard catching hallucinated cart mutations without add_to_cart."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from app.agent.state import GenieState

_USER_CART_EDIT_RE = re.compile(
    r"\b(?:reduce|decrease|lower|back\s+to|make\s+it|change\b.*\bquantity|remove|delete|drop|swap)\b",
    re.IGNORECASE,
)
_CLAIMED_CART_MUTATION_RE = re.compile(
    r"(?:(?:i've|i\s+have|successfully)\s+(?:reduced|updated|changed|added|removed|set)|reduced\s+the\s+quantity|updated\s+your\s+cart)",
    re.IGNORECASE,
)


def _msg_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return " ".join(
            str(b.get("text", ""))
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ).strip()
    return ""


def _latest_human_text(state: GenieState) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            text = _msg_text(msg.content)
            if not text.startswith("GUARDRAIL RETRY:"):
                return text
    return ""


def _latest_ai_text(state: GenieState) -> str:
    messages = state.get("messages") or []
    if not messages:
        return ""
    last = messages[-1]
    if isinstance(last, AIMessage):
        return _msg_text(last.content)
    return ""


def _compact_cart_json(cart_snapshot: dict[str, Any] | None) -> str:
    cart = cart_snapshot or {}
    items = [
        {
            "dish_id": i.get("dish_id"),
            "dish_name": i.get("dish_name"),
            "quantity": i.get("quantity"),
        }
        for i in (cart.get("items") or [])
        if isinstance(i, dict)
    ]
    if cart.get("is_empty") or not items:
        return json.dumps({"is_empty": True, "items": []}, ensure_ascii=False)
    return json.dumps(
        {
            "restaurant_id": cart.get("restaurant_id"),
            "items": items,
        },
        ensure_ascii=False,
    )


def should_trigger_cart_mutation_guard(
    state: GenieState,
    draft_reply: str | None = None,
) -> bool:
    """Return True if the draft reply lacks a required add_to_cart call for this turn."""
    if bool(state.get("cart_guard_retried")):
        return False
    succeeded = set(state.get("turn_succeeded_tools") or [])
    if "add_to_cart" in succeeded:
        return False

    reply_text = draft_reply if draft_reply is not None else _latest_ai_text(state)
    if reply_text and _CLAIMED_CART_MUTATION_RE.search(reply_text):
        return True

    cart = state.get("cart_snapshot") or {}
    cart_items = list(cart.get("items") or [])
    cart_nonempty = (not bool(cart.get("is_empty", True))) and len(cart_items) > 0
    if cart_nonempty:
        user_text = _latest_human_text(state)
        if user_text and _USER_CART_EDIT_RE.search(user_text):
            return True

    return False


async def cart_mutation_guard(state: GenieState) -> dict[str, Any]:
    """Append a corrective retry directive when the LLM skipped add_to_cart."""
    compact_cart = _compact_cart_json(state.get("cart_snapshot"))
    directive = (
        "GUARDRAIL RETRY: You did NOT call add_to_cart in this turn, so the live cart is UNCHANGED "
        f"(current cart: {compact_cart}). You MUST call "
        "add_to_cart(restaurant_id=..., dish_id=..., quantity=..., mode='set') NOW and then "
        "preview_order() before replying."
    )
    return {
        "messages": [HumanMessage(content=directive)],
        "cart_guard_retried": True,
    }
