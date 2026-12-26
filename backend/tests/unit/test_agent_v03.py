"""Unit tests for Genie v0.3 pricing, prompt builder, load_context, confirmation_gate, and post_tool_sync."""

from __future__ import annotations

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.nodes.confirmation_gate import confirmation_gate
from app.agent.nodes.load_context import load_context
from app.agent.nodes.post_tool_sync import post_tool_sync
from app.agent.nodes.routing import MAX_TOOL_STEPS, route_after_gate, route_after_reason
from app.agent.prompts.builder import build_system_prompt
from app.core.pricing import estimate_bedrock_cost_usd


def test_bedrock_cost_estimation() -> None:
    cost_nova = estimate_bedrock_cost_usd("amazon.nova-lite-v1:0", 1_000_000, 1_000_000)
    assert cost_nova == pytest.approx(0.30, rel=1e-4)
    cost_haiku = estimate_bedrock_cost_usd("global.anthropic.claude-haiku-4-5-20251001-v1:0", 1000, 500)
    assert cost_haiku == pytest.approx(0.0035, rel=1e-4)


def test_prompt_builder_contains_policies_and_past_orders() -> None:
    prompt = build_system_prompt(
        user_profile={"city": "Bengaluru", "diet": "veg"},
        cart_snapshot={"is_empty": True},
        past_orders_summary=[{"order_id": "o1", "restaurant_name": "Chaat Hub 1"}],
        working_memory={"selected_restaurant_id": "R001"},
    )
    assert "Ask-vs-Act" in prompt
    assert "Arithmetic Rule" in prompt
    assert "<untrusted_catalog_data>" in prompt
    assert "Chaat Hub 1" in prompt
    assert "R001" in prompt


@pytest.mark.asyncio
async def test_load_context_double_confirmation_for_high_value() -> None:
    # Step 1: awaiting confirmation on >₹2,000 order (combined budget + high-value warning already shown).
    # One explicit affirmative sets BOTH user_confirmed_preview and user_confirmed_high_value.
    state1 = {
        "messages": [HumanMessage(content="haan kar do")],
        "awaiting_confirmation": True,
        "active_confirmation_id": "conf_abc",
        "preview_total_inr": 2500,
        "requires_high_value_reconfirm": True,
        "user_confirmed_preview": False,
        "user_confirmed_high_value": False,
    }
    u1 = await load_context(state1, {"configurable": {"thread_id": "t1"}})
    assert u1["user_confirmed_preview"] is True
    assert u1["user_confirmed_high_value"] is True

    # Step 2: negation clears confirmation state completely
    state2 = {**state1, **u1, "messages": [HumanMessage(content="no wait change it")]}
    u2 = await load_context(state2, {"configurable": {"thread_id": "t1"}})
    assert u2["awaiting_confirmation"] is False
    assert u2["active_confirmation_id"] is None
    assert u2["user_confirmed_preview"] is False
    assert u2["user_confirmed_high_value"] is False


@pytest.mark.asyncio
async def test_confirmation_gate_blocks_and_approves() -> None:
    ai_place = AIMessage(
        content="",
        tool_calls=[{"name": "place_order", "args": {"confirmation_id": "conf_x"}, "id": "c1"}],
    )
    assert route_after_reason({"messages": [ai_place], "turn_tool_steps": 0}) == "confirmation_gate"

    # No preview yet -> blocked
    r1 = await confirmation_gate({"messages": [ai_place]}, {"configurable": {}})
    assert r1["gate_blocked"] is True
    assert route_after_gate(r1) == "agent_reason"

    # Preview exists, no user yes yet -> blocked
    r2 = await confirmation_gate(
        {
            "messages": [ai_place],
            "active_confirmation_id": "conf_x",
            "awaiting_confirmation": True,
            "preview_total_inr": 350,
            "user_confirmed_preview": False,
        },
        {"configurable": {}},
    )
    assert r2["gate_blocked"] is True

    # Empty cart -> returns already-placed / empty-cart guidance instead of "call preview_order first"
    r_empty = await confirmation_gate(
        {"messages": [ai_place], "cart_snapshot": {"is_empty": True, "items": []}},
        {"configurable": {}},
    )
    assert r_empty["gate_blocked"] is True
    assert "cart is currently empty" in r_empty["messages"][0].content.lower()
    assert "already placed" in r_empty["messages"][0].content.lower()
    assert "call preview_order first" not in r_empty["messages"][0].content.lower()

    # >₹2,000 order with preview shown + 1 explicit user confirmation -> approved + injects confirm_high_value=True
    r3 = await confirmation_gate(
        {
            "messages": [ai_place],
            "active_confirmation_id": "conf_x",
            "awaiting_confirmation": True,
            "preview_total_inr": 2500,
            "requires_high_value_reconfirm": True,
            "user_confirmed_preview": True,
            "user_confirmed_high_value": False,
        },
        {"configurable": {}},
    )
    assert r3["gate_blocked"] is False
    assert r3["approved_place_order_args"] == {
        "confirmation_id": "conf_x",
        "confirm_high_value": True,
    }
    assert route_after_gate(r3) == "mcp_tool_executor"

    # >₹2,000 order with BOTH flags set -> also approved + injects confirm_high_value=True
    r4 = await confirmation_gate(
        {
            "messages": [ai_place],
            "active_confirmation_id": "conf_x",
            "awaiting_confirmation": True,
            "preview_total_inr": 2500,
            "requires_high_value_reconfirm": True,
            "user_confirmed_preview": True,
            "user_confirmed_high_value": True,
        },
        {"configurable": {}},
    )
    assert r4["gate_blocked"] is False
    assert r4["approved_place_order_args"] == {
        "confirmation_id": "conf_x",
        "confirm_high_value": True,
    }
    assert route_after_gate(r4) == "mcp_tool_executor"


def test_route_after_reason_respects_max_steps_6() -> None:
    from app.agent.nodes.routing import MAX_TOOL_ROUNDS

    assert MAX_TOOL_STEPS == 12
    assert MAX_TOOL_ROUNDS == 6
    ai_search = AIMessage(
        content="",
        tool_calls=[{"name": "search_restaurants", "args": {}, "id": "c1"}],
    )
    assert route_after_reason({"messages": [ai_search], "turn_tool_steps": 11}) == "mcp_tool_executor"
    assert route_after_reason({"messages": [ai_search], "turn_tool_steps": 12}) == "end"
    assert route_after_reason({"messages": [ai_search], "tool_rounds": 6}) == "end"
    assert route_after_reason({"messages": [ai_search], "force_final_text": True}) == "end"


@pytest.mark.asyncio
async def test_post_tool_sync_memory_injection_and_sse() -> None:
    emitted: list[tuple[str, dict]] = []
    state = {
        "user_profile": {"default_budget": 500},
        "last_tool_messages": [
            {
                "name": "search_restaurants",
                "args": {"min_spice": 3},
                "status": "ok",
                "latency_ms": 120,
                "content": json.dumps(
                    {
                        "restaurants": [
                            {
                                "id": "R007",
                                "name": "Test 7",
                                "cuisine": "Desserts",
                                "rating": 4.2,
                                "eta_mins": 20,
                                "min_safe_dish_price": 150,
                                "injection_sanitized": True,
                            }
                        ]
                    }
                ),
            },
            {
                "name": "preview_order",
                "args": {},
                "status": "ok",
                "latency_ms": 95,
                "content": json.dumps(
                    {
                        "confirmation_id": "conf_123",
                        "total_inr": 250,
                        "requires_high_value_reconfirm": False,
                    }
                ),
            },
        ],
    }
    updates = await post_tool_sync(
        state,
        {"configurable": {"sse_emit": lambda ev, data: emitted.append((ev, data))}},
    )
    assert updates["turn_injections_sanitized"] == 1
    assert updates["active_confirmation_id"] == "conf_123"
    assert updates["awaiting_confirmation"] is True
    assert updates["last_shown_restaurants"][0]["id"] == "R007"
    event_names = [e for e, _ in emitted]
    assert "tool_end" in event_names
    assert "preview_ready" in event_names


@pytest.mark.asyncio
async def test_post_tool_sync_preserves_confirmation_when_preview_repeats_unchanged_cart() -> None:
    state = {
        "active_confirmation_id": "conf_old",
        "preview_cart_hash": "hash_abc",
        "awaiting_confirmation": True,
        "requires_high_value_reconfirm": True,
        "user_confirmed_preview": True,
        "user_confirmed_high_value": False,
        "last_tool_messages": [
            {
                "name": "preview_order",
                "args": {},
                "status": "ok",
                "latency_ms": 50,
                "content": json.dumps(
                    {
                        "confirmation_id": "conf_new",
                        "cart_hash": "hash_abc",
                        "total_inr": 3465,
                        "requires_high_value_reconfirm": True,
                    }
                ),
            }
        ],
    }
    updates = await post_tool_sync(state, {"configurable": {}})
    assert updates["active_confirmation_id"] == "conf_new"
    assert "user_confirmed_preview" not in updates
    assert "user_confirmed_high_value" not in updates
