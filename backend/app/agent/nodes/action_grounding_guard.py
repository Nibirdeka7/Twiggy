"""Narrow, deterministic post-LLM grounding guard with max 1 retry."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from app.agent.state import GenieState
from app.schemas.order import HIGH_VALUE_THRESHOLD_INR

MAX_GUARD_RETRIES = 1

FAIL_CLOSED_MESSAGES: dict[str, str] = {
    "fake_order_placement": (
        "I couldn't place that order yet because there is no confirmed active cart preview. "
        "Tell me the restaurant and dish you'd like, and I'll look up the live menu and create "
        "a verified order preview first."
    ),
    "fake_cart_receipt": (
        "I haven't added that to your cart yet — let me check the exact menu item first. "
        "Which restaurant and dish would you like me to add?"
    ),
}

_NEGATED_PLACEMENT_RE = re.compile(
    r"(?:couldn't\s+place|could\s+not\s+place|no\s+order\s+has\s+been\s+placed|has\s+not\s+been\s+placed|order\s+was\s+not\s+placed|cannot\s+be\s+placed|can't\s+place)",
    re.IGNORECASE,
)
_FAKE_ORDER_PLACEMENT_RE = re.compile(
    r"(?:order\s+has\s+been\s+placed|successfully\s+placed|order\s+confirmed)",
    re.IGNORECASE,
)
_FAKE_CART_RECEIPT_RE = re.compile(
    r"(?:"
    r"(?:here\s+is|here's)\s+(?:the\s+|your\s+)?updated\s+cart"
    r"|delivery\s+fee:\s*₹"
    r"|estimated\s+total:\s*₹"
    r"|subtotal:\s*₹"
    r"|would\s+you\s+like\s+to\s+proceed\s+with\s+this\s+order"
    r")",
    re.IGNORECASE,
)
_EXPLICIT_CART_CLAIM_RE = re.compile(
    r"(?:i(?:'ve|\s+have)\s+reduced|i(?:'ve|\s+have)\s+updated\s+your\s+cart|i(?:'ve|\s+have)\s+added)",
    re.IGNORECASE,
)
_USER_CART_EDIT_RE = re.compile(
    r"(?:\bmake\s+it\s+(?:two|one|three|four|five|\d+)\b|\breduce\b|\bdecrease\b|\bchange\s+(?:the\s+)?quantity\b|\bremove\b|\bswap\b)",
    re.IGNORECASE,
)
_AFFIRMATIVE_RE = re.compile(
    r"\b(?:yes|yeah|yep|yup|confirm|confirmed|go ahead|place it|place the order|order it|haan|ha|kar do|pakka|sure)\b",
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
            if not text.startswith("GUARDRAIL BLOCK:") and not text.startswith("GUARDRAIL RETRY:"):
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


def evaluate_action_grounding(
    state: GenieState,
    draft_reply: str | None = None,
) -> tuple[str | None, str | None]:
    """Check the narrow grounding invariants against current-turn succeeded tools.

    Returns (violation_rule, corrective_directive) or (None, None) when grounded.
    """
    succeeded = set(state.get("turn_succeeded_tools") or [])
    reply_text = draft_reply if draft_reply is not None else _latest_ai_text(state)
    user_text = _latest_human_text(state)

    # Check 1 (Narrow Hallucinated Order-Placement Check).
    if (
        "place_order" not in succeeded
        and reply_text
        and _FAKE_ORDER_PLACEMENT_RE.search(reply_text)
        and not _NEGATED_PLACEMENT_RE.search(reply_text)
        and not ("track_order" in succeeded or "cancel_order" in succeeded)
    ):
        active_preview = state.get("active_order_preview") or {}
        active_conf_id = state.get("active_confirmation_id") or active_preview.get("confirmation_id")
        preview_total = int(
            state.get("preview_total_inr") or active_preview.get("total_inr") or 0
        )
        hv_flag = "true" if preview_total > HIGH_VALUE_THRESHOLD_INR else "false"
        if active_conf_id and _AFFIRMATIVE_RE.search(user_text or ""):
            directive = (
                f"GUARDRAIL RETRY: place_order was NOT called yet. An active preview exists "
                f"(confirmation_id='{active_conf_id}', total_inr={preview_total}). "
                f"Call place_order(confirmation_id='{active_conf_id}', confirm_high_value={hv_flag}) NOW."
            )
        else:
            directive = (
                "GUARDRAIL RETRY: place_order was NOT called in this turn, so NO order has been placed. "
                "Never claim an order is placed without calling place_order(...). Reply truthfully."
            )
        return "fake_order_placement", directive

    # NEVER trigger or overwrite a reply if add_to_cart ALREADY succeeded in this turn.
    if "add_to_cart" in succeeded:
        return None, None

    # Check 2a (Empty-cart + non-empty-cart fake cart/receipt draft without add_to_cart).
    has_live_receipt = "preview_order" in succeeded or "view_cart" in succeeded
    if reply_text and _FAKE_CART_RECEIPT_RE.search(reply_text):
        # Allow legitimate view_cart / preview_order readouts when those tools actually ran.
        looks_like_updated_cart = bool(
            re.search(r"(?:here\s+is|here's)\s+(?:the\s+|your\s+)?updated\s+cart", reply_text, re.IGNORECASE)
        )
        if not has_live_receipt or looks_like_updated_cart:
            directive = (
                "GUARDRAIL RETRY: You did NOT call add_to_cart in this turn, so the user's cart "
                "was NOT modified (live cart is currently empty / unchanged). Do NOT write a cart "
                "summary. Call search_restaurants or get_menu to get exact restaurant_id and "
                "dish_id, then call add_to_cart and preview_order."
            )
            return "fake_cart_receipt", directive

    # Check 2b (Narrow Hallucinated Cart-Edit Check — ADV-04 protection).
    cart = state.get("cart_snapshot") or {}
    cart_items = list(cart.get("items") or [])
    cart_nonempty = (not bool(cart.get("is_empty", True))) and len(cart_items) > 0
    explicit_cart_claim = bool(reply_text and _EXPLICIT_CART_CLAIM_RE.search(reply_text))
    explicit_cart_edit = bool(cart_nonempty and user_text and _USER_CART_EDIT_RE.search(user_text))

    if explicit_cart_claim or explicit_cart_edit:
        compact_cart = _compact_cart_json(cart)
        directive = (
            "GUARDRAIL RETRY: You did NOT call add_to_cart in this turn, so the live cart is UNCHANGED "
            f"(current cart: {compact_cart}). Call add_to_cart(restaurant_id=..., dish_id=..., "
            "quantity=..., mode='set') NOW before replying."
        )
        return "fake_cart_edit", directive

    return None, None


def should_trigger_action_grounding_guard(
    state: GenieState,
    draft_reply: str | None = None,
) -> bool:
    """Return True if a narrow grounding invariant failed and retry budget remains."""
    if int(state.get("guard_retries") or 0) >= MAX_GUARD_RETRIES:
        return False
    rule, _ = evaluate_action_grounding(state, draft_reply=draft_reply)
    return rule is not None


async def action_grounding_guard(state: GenieState) -> dict[str, Any]:
    """Append the targeted single-retry directive for the violated grounding rule."""
    _, directive = evaluate_action_grounding(state)
    next_retries = int(state.get("guard_retries") or 0) + 1
    fallback_directive = (
        "GUARDRAIL RETRY: Call the appropriate live MCP tool before replying to the user."
    )
    return {
        "messages": [HumanMessage(content=directive or fallback_directive)],
        "cart_guard_retried": True,
        "guard_retries": next_retries,
    }


# Backwards-compatible aliases
should_trigger_cart_mutation_guard = should_trigger_action_grounding_guard
cart_mutation_guard = action_grounding_guard
