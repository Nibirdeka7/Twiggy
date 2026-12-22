"""Dynamic system prompt assembly combining persona, policies, profile, cart, past orders, and memory."""

from __future__ import annotations

import json
from typing import Any

from app.agent.prompts.policies import AGENT_POLICIES
from app.agent.prompts.system import SYSTEM_PERSONA


def build_system_prompt(
    *,
    user_profile: dict[str, Any],
    cart_snapshot: dict[str, Any],
    past_orders_summary: list[dict[str, Any]] | None = None,
    working_memory: dict[str, Any] | None = None,
) -> str:
    """Assemble the complete system prompt for each agent reasoning step."""
    profile_json = json.dumps(user_profile, ensure_ascii=False)
    cart_json = json.dumps(cart_snapshot, ensure_ascii=False)
    past_orders_json = json.dumps(past_orders_summary or [], ensure_ascii=False)
    memory_json = json.dumps(working_memory or {}, ensure_ascii=False)
    return (
        f"{SYSTEM_PERSONA}\n"
        f"{AGENT_POLICIES}\n"
        f"<user_profile>{profile_json}</user_profile>\n"
        f"<live_cart>{cart_json}</live_cart>\n"
        f"<past_orders>{past_orders_json}</past_orders>\n"
        f"<working_memory>{memory_json}</working_memory>"
    )
