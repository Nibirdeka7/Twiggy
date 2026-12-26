"""Dynamic system prompt assembly combining persona, policies, profile, cart, past orders, and memory."""

from __future__ import annotations

import json
from typing import Any

from app.agent.prompts.examples import FEW_SHOT_EXAMPLES
from app.agent.prompts.policies import AGENT_POLICIES
from app.agent.prompts.system import SYSTEM_PERSONA


def build_system_prompt_parts(
    *,
    user_profile: dict[str, Any],
    cart_snapshot: dict[str, Any],
    past_orders_summary: list[dict[str, Any]] | None = None,
    working_memory: dict[str, Any] | None = None,
    weather_time_context: dict[str, Any] | None = None,
    active_group_session: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Return (static_system_and_policies, dynamic_context) for Bedrock prompt caching."""
    static_part = f"{SYSTEM_PERSONA}\n{AGENT_POLICIES}\n{FEW_SHOT_EXAMPLES}"
    profile_json = json.dumps(user_profile, ensure_ascii=False)
    cart_json = json.dumps(cart_snapshot, ensure_ascii=False)
    cart_items = list(cart_snapshot.get("items") or [])
    if cart_snapshot.get("is_empty") or not cart_items:
        live_cart_summary = "CURRENT LIVE CART: empty"
    else:
        c_rid = cart_snapshot.get("restaurant_id") or "?"
        c_rname = cart_snapshot.get("restaurant_name") or "?"
        item_lines = [
            f"- dish_id={i.get('dish_id')} | {i.get('dish_name')} | qty={i.get('quantity')} | ₹{i.get('unit_price_inr')}/each"
            for i in cart_items
            if isinstance(i, dict)
        ]
        live_cart_summary = (
            f"CURRENT LIVE CART (restaurant_id={c_rid}, restaurant_name={c_rname}):\n"
            + "\n".join(item_lines)
        )
    past_orders_json = json.dumps(past_orders_summary or [], ensure_ascii=False)
    memory_payload = dict(working_memory or {})
    memory_json = json.dumps(memory_payload, ensure_ascii=False)
    shown_dishes = list(memory_payload.get("last_shown_dishes") or [])[:12]
    lookup_block = ""
    if shown_dishes:
        fallback_rid = str(memory_payload.get("selected_restaurant_id") or "")
        rows = ["dish_id | restaurant_id | name | ₹price | spice | jain"]
        for d in shown_dishes:
            if not isinstance(d, dict):
                continue
            did = d.get("id") or d.get("dish_id") or "?"
            rid = d.get("restaurant_id") or fallback_rid or "?"
            name = d.get("name") or "?"
            price = d.get("price") if d.get("price") is not None else "?"
            spice = d.get("spice_level") if d.get("spice_level") is not None else "?"
            jain = "yes" if d.get("jain_friendly") else "no"
            rows.append(f"{did} | {rid} | {name} | ₹{price} | {spice} | {jain}")
        lookup_block = "\n" + "\n".join(rows)
    weather_block = (
        f"\n<weather_and_time>{json.dumps(weather_time_context, ensure_ascii=False)}</weather_and_time>"
        if weather_time_context
        else ""
    )
    group_block = (
        f"\n<active_group_session>{json.dumps(active_group_session, ensure_ascii=False)}</active_group_session>"
        if active_group_session
        else ""
    )
    dynamic_part = (
        f"<user_profile>{profile_json}</user_profile>\n"
        f"{live_cart_summary}\n"
        f"<live_cart>{cart_json}</live_cart>\n"
        f"<past_orders>{past_orders_json}</past_orders>\n"
        f"<working_memory>{memory_json}{lookup_block}</working_memory>{weather_block}{group_block}"
    )
    return static_part, dynamic_part


def build_system_prompt(
    *,
    user_profile: dict[str, Any],
    cart_snapshot: dict[str, Any],
    past_orders_summary: list[dict[str, Any]] | None = None,
    working_memory: dict[str, Any] | None = None,
    weather_time_context: dict[str, Any] | None = None,
    active_group_session: dict[str, Any] | None = None,
) -> str:
    """Assemble the complete system prompt string for each agent reasoning step."""
    static_part, dynamic_part = build_system_prompt_parts(
        user_profile=user_profile,
        cart_snapshot=cart_snapshot,
        past_orders_summary=past_orders_summary,
        working_memory=working_memory,
        weather_time_context=weather_time_context,
        active_group_session=active_group_session,
    )
    return f"{static_part}\n{dynamic_part}"
