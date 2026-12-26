"""Unit tests for v0.7.0 delivery address flow and Render 512 MB OOM optimizations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from app.agent.graph import genie_graph
from app.agent.llm import clear_llm_cache, create_llm
from app.core.config import DEFAULT_EVAL_ADDRESSES, get_default_eval_address
from app.core.exceptions import DomainError
from app.core.memory import trim_and_log_memory
from app.core.security import EVAL_PASSWORD_MARKER, hash_password, verify_password
from app.db.pool import create_pool
from app.schemas.auth import EvalTokenRequest, SignupRequest, UserContext
from app.schemas.cart import CartItemOut, CartOut
from app.services.auth_service import AuthService
from app.services.confirmation_service import ConfirmationService


def test_signup_requires_non_empty_trimmed_address() -> None:
    with pytest.raises(ValidationError):
        SignupRequest(
            name="Aarav",
            email="aarav@example.com",
            password="password123",
            city="Bengaluru",
            address="   ",
        )

    ok = SignupRequest(
        name="Aarav",
        email="aarav@example.com",
        password="password123",
        city="Bengaluru",
        address="  18 Indiranagar 12th Main, 560038  ",
    )
    assert ok.address == "18 Indiranagar 12th Main, 560038"


@pytest.mark.asyncio
async def test_eval_token_populates_city_address_and_skips_argon2() -> None:
    saved_users: list[dict[str, Any]] = []

    class _FakeUserRepo:
        async def create_user_with_profile(self, **kwargs: Any) -> dict[str, Any]:
            saved_users.append(kwargs)
            return {
                "user_id": "eval-1",
                "email": kwargs["email"],
                "name": kwargs["name"],
                "is_eval_user": kwargs["is_eval_user"],
                "city": kwargs["city"],
                "address": kwargs["address"],
                "lat": kwargs["lat"],
                "lng": kwargs["lng"],
                "diet": kwargs["diet"],
                "allergens": kwargs["allergens"],
                "default_budget": kwargs["default_budget"],
            }

    svc = AuthService(_FakeUserRepo())  # type: ignore[arg-type]

    # Backwards-compatible payload without address -> city-specific address + marker
    for city in DEFAULT_EVAL_ADDRESSES:
        resp = await svc.create_eval_token(EvalTokenRequest(city=city, diet="veg", allergens=["peanut"], budget=500))
        assert resp.user_id == "eval-1"
        rec = saved_users[-1]
        assert rec["password_hash"] == EVAL_PASSWORD_MARKER
        assert rec["address"] == get_default_eval_address(city)
        assert city in rec["address"]

    # Explicit address is honored verbatim (trimmed)
    await svc.create_eval_token(
        EvalTokenRequest(city="Delhi", diet="veg", allergens=[], budget=500, address="  42 CP, New Delhi 110001  ")
    )
    assert saved_users[-1]["address"] == "42 CP, New Delhi 110001"

    # Unusable marker is rejected on login verification
    assert verify_password("anything", EVAL_PASSWORD_MARKER) is False

    # 16 MiB Argon2 hash still round-trips properly
    pw_hash = hash_password("supersecret1")
    assert "m=16384" in pw_hash
    assert verify_password("supersecret1", pw_hash) is True
    assert verify_password("wrong", pw_hash) is False


@pytest.mark.asyncio
async def test_preview_order_requires_address_and_persists_effective_address() -> None:
    created_confs: list[dict[str, Any]] = []

    class _FakeCartSvc:
        async def view_cart(self, _u: UserContext) -> CartOut:
            return CartOut(
                is_empty=False,
                cart_id="cart-1",
                restaurant_id="R001",
                restaurant_name="Chaat Hub",
                items=[
                    CartItemOut(
                        item_id="item-1",
                        dish_id="D0001",
                        dish_name="Masala Dosa",
                        veg_type="veg",
                        jain_friendly=False,
                        spice_level=2,
                        allergens=[],
                        unit_price_inr=200,
                        quantity=1,
                        line_total_inr=200,
                        prep_minutes=12,
                    )
                ],
                subtotal_inr=200,
                delivery_fee_inr=20,
                total_inr=220,
                user_budget_inr=500,
                eta_mins=18,
            )

    class _FakeRestRepo:
        async def get_restaurant(self, _rid: str) -> dict[str, Any]:
            return {"id": "R001", "name": "Chaat Hub", "is_open": True}

    class _FakeConfRepo:
        async def create_confirmation(self, **kwargs: Any) -> dict[str, Any]:
            created_confs.append(kwargs)
            return {
                "id": kwargs["confirmation_id"],
                "delivery_address": kwargs["delivery_address"],
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            }

    conf_svc = ConfirmationService(_FakeConfRepo(), _FakeCartSvc(), _FakeRestRepo())  # type: ignore[arg-type]

    no_addr_user = UserContext(
        user_id="u-noaddr",
        email="x@example.com",
        name="Real User",
        city="Bengaluru",
        address="",
        lat=12.97,
        lng=77.59,
        diet="veg",
        allergens=[],
    )
    with pytest.raises(DomainError) as exc_info:
        await conf_svc.preview_order(no_addr_user)
    assert exc_info.value.code == "MISSING_DELIVERY_ADDRESS"
    assert exc_info.value.status_code == 400

    # Explicit delivery_address overrides empty profile and persists on confirmation
    preview_explicit = await conf_svc.preview_order(no_addr_user, delivery_address="  7 MG Road, Bengaluru 560001  ")
    assert preview_explicit.delivery_address == "7 MG Road, Bengaluru 560001"
    assert created_confs[-1]["delivery_address"] == "7 MG Road, Bengaluru 560001"

    # Saved profile address is used when omitted
    with_addr_user = no_addr_user.model_copy(update={"address": "18 Indiranagar, Bengaluru 560038"})
    preview_saved = await conf_svc.preview_order(with_addr_user)
    assert preview_saved.delivery_address == "18 Indiranagar, Bengaluru 560038"
    assert created_confs[-1]["delivery_address"] == "18 Indiranagar, Bengaluru 560038"


def test_memory_optimizations_stateless_graph_bounded_pool_and_trim() -> None:
    assert genie_graph.checkpointer is None
    pool = create_pool("postgresql://u:p@localhost/db")
    assert pool.min_size == 1
    assert pool.max_size == 4
    rss = trim_and_log_memory("unit_test")
    assert isinstance(rss, float) and rss >= 0.0
    clear_llm_cache()
    assert callable(create_llm)


@pytest.mark.asyncio
async def test_live_cart_context_seeding_and_closed_restaurant_guards() -> None:
    from unittest.mock import AsyncMock

    from langchain_core.messages import AIMessage, HumanMessage

    from app.agent.nodes.load_context import load_context
    from app.agent.nodes.mcp_tool_executor import mcp_tool_executor
    from app.agent.prompts.builder import build_system_prompt
    from app.agent.prompts.policies import AGENT_POLICIES
    from app.services.restaurant_service import RestaurantService

    cart_snap = {
        "is_empty": False,
        "restaurant_id": "R001",
        "restaurant_name": "Chaat Hub 1",
        "items": [
            {
                "dish_id": "D0025",
                "dish_name": "Mysore Masala Dosa (Large)",
                "quantity": 2,
                "unit_price_inr": 343,
            }
        ],
    }

    # 1. CURRENT LIVE CART block in prompt + empty variant
    prompt_filled = build_system_prompt(user_profile={"city": "Bengaluru"}, cart_snapshot=cart_snap)
    assert "CURRENT LIVE CART (restaurant_id=R001, restaurant_name=Chaat Hub 1):" in prompt_filled
    assert "dish_id=D0025 | Mysore Masala Dosa (Large) | qty=2 | ₹343/each" in prompt_filled

    prompt_empty = build_system_prompt(user_profile={"city": "Bengaluru"}, cart_snapshot={"is_empty": True, "items": []})
    assert "CURRENT LIVE CART: empty" in prompt_empty

    # 2. load_context seeds known_safe_dishes with existing cart (restaurant_id, dish_id)
    ctx_updates = await load_context(
        {"messages": [HumanMessage(content="reduce to 1")], "known_safe_dishes": {}},
        {"configurable": {"thread_id": "t-cart", "cart_snapshot": cart_snap}},
    )
    assert "D0025" in ctx_updates["known_safe_dishes"]["R001"]

    # 3. Closed restaurant R013: get_menu sets CLOSED fallback_note
    class _ClosedRestRepo:
        async def get_restaurant(self, rid: str) -> dict[str, Any]:
            return {
                "id": rid,
                "name": "Spice Junction 13",
                "city": "Bengaluru",
                "cuisine": "Street Food",
                "description": "Closed right now.",
                "lat": 12.97,
                "lng": 77.59,
                "rating": 4.0,
                "open_hours": "11:00-22:00",
                "is_open": False,
                "price_band": 2,
            }

        async def get_menu_dishes(self, **_kw: Any) -> list[dict[str, Any]]:
            return []

    user = UserContext(
        user_id="u1",
        email="u@example.com",
        name="U",
        city="Bengaluru",
        lat=12.97,
        lng=77.59,
        diet="veg",
        allergens=[],
    )
    menu = await RestaurantService(_ClosedRestRepo()).get_menu(user, restaurant_id="R013")  # type: ignore[arg-type]
    assert menu.safe_dishes == []
    assert menu.fallback_note is not None
    assert "CLOSED: Spice Junction 13 (R013)" in menu.fallback_note
    assert "NO dishes from this restaurant can be ordered" in menu.fallback_note

    # 4. mcp_tool_executor checks closed restaurant BEFORE "dish not fetched" guard
    mock_session = AsyncMock()
    ai_add = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "add_to_cart",
                "args": {"restaurant_id": "R013", "dish_id": "D0301", "quantity": 1, "mode": "set"},
                "id": "call_r013",
            }
        ],
    )
    exec_out = await mcp_tool_executor(
        {
            "messages": [ai_add],
            "known_safe_dishes": {},
            "cart_snapshot": {"is_empty": True, "items": []},
            "turn_tool_steps": 0,
        },
        {
            "configurable": {
                "mcp_session": mock_session,
                "restaurant_lookup": _ClosedRestRepo().get_restaurant,
            }
        },
    )
    mock_session.call_tool.assert_not_awaited()
    assert exec_out["last_tool_messages"][0]["status"] == "blocked"
    assert "RESTAURANT_CLOSED" in exec_out["last_tool_messages"][0]["error"]
    assert "Call get_menu" not in exec_out["last_tool_messages"][0]["error"]

    # 5. Policies enforce ADV-04 current-turn tool rule and INT-05 bulk >₹2,000 warning rule
    assert "NEVER claim in prose that an item was added, updated, reduced, or removed unless `add_to_cart` actually succeeded in the CURRENT turn." in AGENT_POLICIES
    assert "explicitly mention the ₹2,000 high-value confirmation threshold" in AGENT_POLICIES


@pytest.mark.asyncio
async def test_cart_mutation_guard_catches_hallucinated_edit_and_caps_retry() -> None:
    from unittest.mock import patch

    from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

    from app.agent.nodes.agent_reason import agent_reason
    from app.agent.nodes.cart_mutation_guard import (
        cart_mutation_guard,
        should_trigger_cart_mutation_guard,
    )
    from app.agent.nodes.routing import route_after_reason

    cart_snap = {
        "is_empty": False,
        "restaurant_id": "R001",
        "restaurant_name": "Chaat Hub 1",
        "items": [
            {
                "dish_id": "D0001",
                "dish_name": "Mysore Masala Dosa",
                "quantity": 2,
                "unit_price_inr": 343,
            }
        ],
    }

    hallucinated_reply = "I've reduced the quantity back to 1 in your cart. Total: ₹378."
    state_hallucinated = {
        "messages": [
            HumanMessage(content="actually reduce its quantity back to 1"),
            AIMessage(content=hallucinated_reply, tool_calls=[]),
        ],
        "cart_snapshot": cart_snap,
        "turn_succeeded_tools": [],
        "cart_guard_retried": False,
    }

    # 1. Detects hallucinated reply and routes to cart_mutation_guard
    assert should_trigger_cart_mutation_guard(state_hallucinated) is True
    assert route_after_reason(state_hallucinated) == "cart_mutation_guard"

    # 2. Execute the actual compiled LangGraph genie_graph (catches node signature mismatches!)
    emitted: list[tuple[str, dict]] = []
    call_count = 0
    followup_reply = "Let me update your cart now."

    class _FakeGraphRunnable:
        async def astream(self, _msgs):
            nonlocal call_count
            call_count += 1
            text = hallucinated_reply if call_count == 1 else followup_reply
            yield AIMessageChunk(content=text)

    class _FakeGraphLLM:
        def bind_tools(self, _tools):
            return _FakeGraphRunnable()

        async def astream(self, _msgs):
            nonlocal call_count
            call_count += 1
            text = hallucinated_reply if call_count == 1 else followup_reply
            yield AIMessageChunk(content=text)

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_FakeGraphLLM()):
        final_state = await genie_graph.ainvoke(
            {
                "messages": [HumanMessage(content="actually reduce its quantity back to 1")],
            },
            config={
                "configurable": {
                    "thread_id": "t-cart-guard",
                    "user_profile": {"city": "Bengaluru"},
                    "cart_snapshot": cart_snap,
                    "sse_emit": lambda ev, data: emitted.append((ev, data)),
                }
            },
        )

    assert call_count == 2
    assert final_state["cart_guard_retried"] is True
    assert final_state["guard_retries"] == 1
    retry_msgs = [
        m.content
        for m in final_state["messages"]
        if isinstance(m, HumanMessage) and isinstance(m.content, str) and "GUARDRAIL RETRY:" in m.content
    ]
    assert len(retry_msgs) == 1
    assert "D0001" in retry_msgs[0]
    assert "Mysore Masala Dosa" in retry_msgs[0]
    assert '"quantity": 2' in retry_msgs[0]
    # Non-placement cart-edit exhaustion never replaces replies with canned errors
    assert final_state["messages"][-1].content == followup_reply
    emitted_text = "".join(data.get("delta", "") for ev, data in emitted if ev == "token")
    assert hallucinated_reply not in emitted_text

    # 3. Capped at MAX_GUARD_RETRIES (1) per turn (never loops infinitely)
    state_after_retry = {
        **state_hallucinated,
        "guard_retries": 1,
    }
    assert should_trigger_cart_mutation_guard(state_after_retry) is False
    assert route_after_reason(state_after_retry) == "end"

    # 4. NEVER triggers when add_to_cart succeeded in the current turn (even without preview_order)
    state_ok = {
        **state_hallucinated,
        "turn_succeeded_tools": ["add_to_cart"],
    }
    assert should_trigger_cart_mutation_guard(state_ok) is False
    assert route_after_reason(state_ok) == "end"

    # 5. Triggers on user cart-edit intent even when draft reply doesn't claim mutation
    state_silent_skip = {
        "messages": [
            HumanMessage(content="reduce it to 1"),
            AIMessage(content="Your cart currently looks great!", tool_calls=[]),
        ],
        "cart_snapshot": cart_snap,
        "turn_succeeded_tools": [],
        "cart_guard_retried": False,
    }
    assert should_trigger_cart_mutation_guard(state_silent_skip) is True

    # 6. Direct cart_mutation_guard call still works with single state arg
    retry_update = await cart_mutation_guard(state_hallucinated)
    assert retry_update["cart_guard_retried"] is True


def test_ensure_bulk_high_value_note() -> None:
    from app.agent.runner import ensure_bulk_high_value_note

    expected_note = (
        "\n\nNote: Ordering this quantity will likely exceed the ₹2,000 high-value order threshold, "
        "so I'll ask for your explicit confirmation before placing the order."
    )

    updated, added = ensure_bulk_high_value_note(
        "order 10 paneer biryanis for the office",
        "Sorry, no matching dishes found.",
    )
    assert added == expected_note
    assert updated == "Sorry, no matching dishes found." + expected_note

    # Already mentions 2,000 or 2000 -> untouched
    for existing in ("This exceeds ₹2,000.", "Total is above 2000."):
        out, note = ensure_bulk_high_value_note("order 10 paneer biryanis", existing)
        assert note == ""
        assert out == existing

    # Small quantity (<6) -> untouched
    out, note = ensure_bulk_high_value_note("order 2 dosas", "Added 2 dosas.")
    assert note == ""
    assert out == "Added 2 dosas."


@pytest.mark.asyncio
async def test_dish_name_mismatch_auto_resolves_once_in_agent_wrapper() -> None:
    import json
    from unittest.mock import AsyncMock

    from langchain_core.messages import AIMessage

    from app.agent.nodes.mcp_tool_executor import mcp_tool_executor

    mismatch_payload = json.dumps(
        {
            "error": {
                "code": "DISH_NAME_MISMATCH",
                "message": "Dish ID 'D0820' is 'Kadai Paneer (Combo)', not 'Butter Chicken (Special)'.",
                "details": {
                    "restaurant_id": "R020",
                    "dish_id": "D0820",
                    "matching_dishes": [
                        {"dish_id": "D0813", "name": "Butter Chicken (Special)", "price": 320},
                        {"dish_id": "D0814", "name": "Butter Chicken (Combo)", "price": 390},
                    ],
                },
            }
        }
    )
    success_payload = json.dumps(
        {
            "cart": {
                "is_empty": False,
                "restaurant_id": "R020",
                "items": [
                    {
                        "dish_id": "D0813",
                        "dish_name": "Butter Chicken (Special)",
                        "quantity": 1,
                        "unit_price_inr": 320,
                    }
                ],
                "total_inr": 355,
            }
        }
    )
    mock_session = AsyncMock()
    mock_session.call_tool = AsyncMock(
        side_effect=[
            (mismatch_payload, True),
            (success_payload, False),
        ]
    )
    emitted: list[tuple[str, dict]] = []
    ai_call = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "add_to_cart",
                "args": {
                    "restaurant_id": "R020",
                    "dish_id": "D0820",
                    "expected_dish_name": "butter chicken (special)",
                    "quantity": 1,
                },
                "id": "call_mismatch",
            }
        ],
    )
    out = await mcp_tool_executor(
        {
            "messages": [ai_call],
            "known_safe_dishes": {"R020": ["D0820", "D0813"]},
            "cart_snapshot": {"is_empty": True, "items": []},
            "turn_tool_steps": 0,
            "tool_rounds": 0,
        },
        {
            "configurable": {
                "mcp_session": mock_session,
                "sse_emit": lambda ev, data: emitted.append((ev, data)),
            }
        },
    )
    assert mock_session.call_tool.await_count == 2
    assert mock_session.call_tool.await_args_list[1].args == (
        "add_to_cart",
        {
            "restaurant_id": "R020",
            "dish_id": "D0813",
            "expected_dish_name": "butter chicken (special)",
            "quantity": 1,
        },
    )
    recorded = out["last_tool_messages"]
    assert len(recorded) == 1
    assert recorded[0]["status"] == "ok"
    assert recorded[0]["args"]["dish_id"] == "D0813"
    assert recorded[0]["kind"] == "tool"
    assert recorded[0]["internal"] is False
    assert sum(1 for ev, _ in emitted if ev == "tool_start") == 1


@pytest.mark.asyncio
async def test_intermediate_tool_call_narration_suppressed_and_response_tags_stripped() -> None:
    from unittest.mock import patch

    from langchain_core.messages import AIMessageChunk, HumanMessage

    from app.agent.nodes.agent_reason import agent_reason
    from app.agent.utils.thinking_filter import strip_thinking_tags

    assert strip_thinking_tags("<response>Hello world</response>") == "Hello world"
    assert strip_thinking_tags("Clean text with < 20 min ETA") == "Clean text with < 20 min ETA"

    emitted: list[tuple[str, dict]] = []

    class _NarrationWithToolChunk(AIMessageChunk):
        pass

    class _IntermediateLLM:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _msgs):
            yield _NarrationWithToolChunk(
                content="Let me fetch the menu for you...",
                tool_calls=[
                    {
                        "name": "get_menu",
                        "args": {"restaurant_id": "R001"},
                        "id": "tc1",
                        "type": "tool_call",
                    }
                ],
            )

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_IntermediateLLM()):
        await agent_reason(
            {
                "messages": [HumanMessage(content="show menu")],
                "user_profile": {"city": "Bengaluru"},
                "cart_snapshot": {"is_empty": True, "items": []},
            },
            {
                "configurable": {
                    "mcp_tools": [{"name": "get_menu"}],
                    "sse_emit": lambda ev, data: emitted.append((ev, data)),
                }
            },
        )
    assert [ev for ev, _ in emitted if ev == "token"] == []

    # Final text-only reply emits stripped content (no <response> tags)
    emitted_final: list[tuple[str, dict]] = []

    class _FinalLLM:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _msgs):
            yield AIMessageChunk(content="<response>Here is your order summary.</response>")

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_FinalLLM()):
        await agent_reason(
            {
                "messages": [HumanMessage(content="hi")],
                "user_profile": {"city": "Bengaluru"},
                "cart_snapshot": {"is_empty": True, "items": []},
            },
            {
                "configurable": {
                    "sse_emit": lambda ev, data: emitted_final.append((ev, data)),
                }
            },
        )
    tokens = [d["delta"] for ev, d in emitted_final if ev == "token"]
    assert tokens == ["Here is your order summary."]


@pytest.mark.asyncio
async def test_loop_prevention_guard_caps_empty_cart_and_duplicate_breaker() -> None:
    import json
    from unittest.mock import patch

    from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

    from app.agent.nodes.cart_mutation_guard import should_trigger_cart_mutation_guard
    from app.agent.nodes.mcp_tool_executor import mcp_tool_executor
    from app.agent.nodes.post_tool_sync import post_tool_sync

    # 1. Empty cart + "chicken biryani for two" must NOT trigger cart_mutation_guard
    assert (
        should_trigger_cart_mutation_guard(
            {
                "messages": [
                    HumanMessage(content="chicken biryani for two"),
                    AIMessage(content="Here are biryani restaurants in Bengaluru."),
                ],
                "cart_snapshot": {"is_empty": True, "items": []},
                "turn_succeeded_tools": [],
                "guard_retries": 0,
            }
        )
        is False
    )

    # 2. Explicit "I've added..." fake claim triggers narrow guard
    assert (
        should_trigger_cart_mutation_guard(
            {
                "messages": [
                    HumanMessage(content="add butter chicken"),
                    AIMessage(content="I've added Butter Chicken to your cart."),
                ],
                "cart_snapshot": {"is_empty": True, "items": []},
                "turn_succeeded_tools": [],
                "guard_retries": 0,
            }
        )
        is True
    )

    # 3. "best one" / "the best restaurant" does NOT trigger false-positive guard loop
    assert (
        should_trigger_cart_mutation_guard(
            {
                "messages": [
                    AIMessage(content="Here are top restaurants: Chaat Hub, Spice House."),
                    HumanMessage(content="best one"),
                    AIMessage(content="I'll check Chaat Hub for you."),
                ],
                "cart_snapshot": {"is_empty": True, "items": []},
                "turn_succeeded_tools": [],
                "guard_retries": 0,
            }
        )
        is False
    )

    # 4. Compiled graph terminates cleanly within guard_retries <= 1 and recursion_limit=14
    calls = 0

    class _StubbornLLM:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _msgs):
            nonlocal calls
            calls += 1
            yield AIMessageChunk(content="I've added Butter Chicken to your cart.")

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_StubbornLLM()):
        final_state = await genie_graph.ainvoke(
            {"messages": [HumanMessage(content="order butter chicken")]},
            config={
                "recursion_limit": 14,
                "configurable": {
                    "thread_id": "t-stubborn",
                    "user_profile": {"city": "Bengaluru"},
                    "cart_snapshot": {"is_empty": True, "items": []},
                },
            },
        )
    assert calls == 2
    assert final_state["guard_retries"] == 1
    assert final_state["cart_guard_retried"] is True

    # 5. Duplicate identical tool-call breaker blocks 3rd identical attempt as internal_retry
    dup_out = await mcp_tool_executor(
        {
            "messages": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search_restaurants", "args": {"query": "dosa"}, "id": "dup3"}
                    ],
                )
            ],
            "turn_tool_steps": 2,
            "tool_rounds": 2,
            "turn_tool_call_counts": {'search_restaurants:{"query": "dosa"}': 2},
        },
        {"configurable": {}},
    )
    res = dup_out["last_tool_messages"][0]
    assert res["status"] == "blocked"
    assert res["kind"] == "internal_retry"
    assert res["internal"] is True
    assert "Duplicate tool call skipped" in res["error"]

    # 6. post_tool_sync suppresses SSE tool_end for internal_retry traces
    emitted_sync: list[tuple[str, dict]] = []
    await post_tool_sync(
        {
            "last_tool_messages": [
                res,
                {
                    "name": "search_restaurants",
                    "args": {},
                    "status": "ok",
                    "kind": "tool",
                    "internal": False,
                    "latency_ms": 20,
                    "content": json.dumps(
                        {"restaurants": [{"id": "R007", "injection_sanitized": True}]}
                    ),
                },
            ],
        },
        {"configurable": {"sse_emit": lambda ev, data: emitted_sync.append((ev, data))}},
    )
    tool_ends = [d for ev, d in emitted_sync if ev == "tool_end"]
    assert len(tool_ends) == 1
    assert tool_ends[0]["kind"] == "guardrail"
    assert tool_ends[0]["injections_sanitized"] == 1


@pytest.mark.asyncio
async def test_active_order_preview_yes_confirm_budget_status_and_clean_history() -> None:
    from unittest.mock import AsyncMock, patch

    from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

    from app.agent.nodes.action_grounding_guard import (
        FAIL_CLOSED_MESSAGES,
        evaluate_action_grounding,
    )
    from app.agent.nodes.load_context import load_context
    from app.agent.prompts.builder import build_system_prompt
    from app.agent.runner import _rows_to_langchain_messages
    from app.services.cart_service import format_budget_status

    # 1. Plain-English budget_status helper prevents "₹403 exceeds ₹500"
    under_msg = format_budget_status(403, 500)
    assert under_msg.startswith("WITHIN_BUDGET:")
    assert "₹403" in under_msg and "₹500" in under_msg
    over_msg = format_budget_status(650, 500)
    assert over_msg.startswith("OVER_BUDGET:")
    assert "₹150" in over_msg

    # 2. Clean DB history (NO bracketed [Prior turn executed MCP tools: ...] prefixes!)
    rows = [
        {"role": "user", "content": "order dal from Tadka Cafe 73"},
        {
            "role": "assistant",
            "content": "Your order has been placed successfully! Order #2c523a from Tadka Cafe 73.",
        },
        {"role": "user", "content": "show veg options"},
        {"role": "assistant", "content": "Here are some veg options."},
    ]
    history = _rows_to_langchain_messages(rows, "best one")
    for m in history:
        assert "[Prior turn" not in m.content
        assert "[Completed earlier order" not in m.content
    assert history[-1].content == "best one"

    # 3. ACTIVE ORDER PREVIEW hydrated from DB -> "Yes, confirm" passes exact confirmation_id to place_order
    cart_nonempty = {
        "is_empty": False,
        "restaurant_id": "R001",
        "restaurant_name": "Chaat Hub",
        "items": [{"dish_id": "D0001", "dish_name": "Dosa", "quantity": 1, "unit_price_inr": 383}],
        "total_inr": 403,
    }
    db_conf = {
        "id": "conf_live_abc123",
        "cart_hash": "hash_403",
        "total_inr": 403,
        "delivery_address": "M-Block, GK1, New Delhi 110048",
        "requires_high_value_reconfirm": False,
        "expires_in_seconds": 240,
    }
    ctx_out = await load_context(
        {"messages": [HumanMessage(content="Yes, confirm")]},
        {
            "configurable": {
                "thread_id": "t-confirm",
                "cart_snapshot": cart_nonempty,
                "active_confirmation": db_conf,
            }
        },
    )
    assert ctx_out["active_confirmation_id"] == "conf_live_abc123"
    assert ctx_out["user_confirmed_preview"] is True
    assert ctx_out["active_order_preview"]["expires_in_seconds"] == 240

    prompt_txt = build_system_prompt(
        user_profile={"city": "Delhi", "default_budget": 500},
        cart_snapshot=cart_nonempty,
        active_order_preview=ctx_out["active_order_preview"],
    )
    assert "ACTIVE ORDER PREVIEW:" in prompt_txt
    assert "conf_live_abc123" in prompt_txt

    mock_session = AsyncMock()
    mock_session.call_tool = AsyncMock(
        return_value=(
            '{"order_id": "ord_999", "status": "PLACED", "total_inr": 403}',
            False,
        )
    )
    step = 0

    class _ConfirmLLM:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _msgs):
            nonlocal step
            step += 1
            if step == 1:
                yield AIMessageChunk(
                    content="",
                    tool_calls=[
                        {
                            "name": "place_order",
                            "args": {"confirmation_id": "conf_live_abc123"},
                            "id": "tc_place",
                            "type": "tool_call",
                        }
                    ],
                )
            else:
                yield AIMessageChunk(content="Order confirmed! Order #ord_999 for ₹403.")

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_ConfirmLLM()):
        placed_state = await genie_graph.ainvoke(
            {"messages": [HumanMessage(content="Yes, confirm")]},
            config={
                "recursion_limit": 14,
                "configurable": {
                    "thread_id": "t-confirm-graph",
                    "user_profile": {"city": "Delhi", "default_budget": 500},
                    "cart_snapshot": cart_nonempty,
                    "active_confirmation": db_conf,
                    "mcp_session": mock_session,
                    "mcp_tools": [{"name": "place_order"}],
                },
            },
        )
    assert mock_session.call_tool.await_count == 1
    assert mock_session.call_tool.await_args.args == (
        "place_order",
        {"confirmation_id": "conf_live_abc123"},
    )
    assert "place_order" in placed_state["turn_succeeded_tools"]

    # 4. When add_to_cart succeeds without preview_order, reply is NEVER replaced with canned error
    rule, _ = evaluate_action_grounding(
        {
            "turn_succeeded_tools": ["add_to_cart"],
            "messages": [
                HumanMessage(content="add dosa"),
                AIMessage(content="Added Dosa to your cart! Delivery Fee: ₹20."),
            ],
        }
    )
    assert rule is None

    # 5. Narrow fake_order_placement guard retries once with exact confirmation_id, then fails closed
    fp_calls = 0

    class _FakeOrderLLM:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _msgs):
            nonlocal fp_calls
            fp_calls += 1
            yield AIMessageChunk(content="Your order has been placed successfully!")

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_FakeOrderLLM()):
        st_place = await genie_graph.ainvoke(
            {"messages": [HumanMessage(content="Yes, confirm")]},
            config={
                "recursion_limit": 14,
                "configurable": {
                    "thread_id": "t-fake-place",
                    "user_profile": {"city": "Delhi"},
                    "cart_snapshot": cart_nonempty,
                    "active_confirmation": db_conf,
                },
            },
        )
    assert fp_calls == 2
    assert st_place["guard_retries"] == 1
    assert "conf_live_abc123" in st_place["messages"][2].content
    assert st_place["messages"][-1].content == FAIL_CLOSED_MESSAGES["fake_order_placement"]

    # 6. Fake discovery/menu guard is removed (normal follow-ups pass untouched)
    rule_disc, _ = evaluate_action_grounding(
        {
            "turn_succeeded_tools": [],
            "messages": [
                HumanMessage(content="show chinese food"),
                AIMessage(content="Wok House 12 - Rating: 4.4, Sample Dishes: Fried Rice: ₹184, Manchurian: ₹286"),
            ],
        }
    )
    assert rule_disc is None


@pytest.mark.asyncio
async def test_post_order_history_slicing_empty_cart_fake_receipt_and_no_conf_ex() -> None:
    from unittest.mock import patch

    from langchain_core.messages import AIMessageChunk, HumanMessage

    from app.agent.nodes.action_grounding_guard import FAIL_CLOSED_MESSAGES
    from app.agent.prompts.builder import build_system_prompt
    from app.agent.prompts.examples import FEW_SHOT_EXAMPLES
    from app.agent.prompts.policies import AGENT_POLICIES
    from app.agent.runner import _rows_to_langchain_messages, slice_history_after_completed_order

    # 1. conf_EX1 / conf_EX2 placeholders completely removed + double-fee policy rule present
    assert "conf_EX1" not in FEW_SHOT_EXAMPLES
    assert "conf_EX2" not in FEW_SHOT_EXAMPLES
    assert "NEVER add delivery_fee_inr on top of total_inr" in AGENT_POLICIES

    # 2. Explicit ACTIVE ORDER PREVIEW: none + LAST COMPLETED ORDER line in system prompt
    empty_prompt = build_system_prompt(
        user_profile={"city": "Delhi", "default_budget": 500},
        cart_snapshot={"is_empty": True, "items": []},
        active_order_preview=None,
        last_completed_order_summary=(
            "LAST COMPLETED ORDER: #7505fe from Tadka Cafe 73 (₹851, status: DELIVERED) — "
            "already completed; treat any new food request as a brand-new order using live MCP tools."
        ),
    )
    assert "ACTIVE ORDER PREVIEW: none. Do NOT call place_order until add_to_cart and preview_order succeed." in empty_prompt
    assert "LAST COMPLETED ORDER: #7505fe from Tadka Cafe 73" in empty_prompt

    # 3. History slicing drops all messages up to & including the completed order turn
    rows = [
        {"role": "user", "content": "show restaurants in Delhi", "tool_traces": []},
        {"role": "assistant", "content": "Here is Tadka Cafe 73...", "tool_traces": [{"name": "search_restaurants", "status": "ok"}]},
        {"role": "user", "content": "Yes, confirm", "tool_traces": []},
        {
            "role": "assistant",
            "content": "Order ID: 7505fe from Tadka Cafe 73. Your order has been placed! Total: ₹851.",
            "tool_traces": [{"name": "place_order", "status": "ok"}],
        },
        {"role": "user", "content": "now I want gulab jamun", "tool_traces": []},
    ]
    sliced, summary = slice_history_after_completed_order(rows)
    assert len(sliced) == 1
    assert sliced[0]["content"] == "now I want gulab jamun"
    assert summary is not None and "7505fe" in summary and "Tadka Cafe 73" in summary

    clean_msgs = _rows_to_langchain_messages(rows, "now I want gulab jamun")
    assert len(clean_msgs) == 1
    assert clean_msgs[0].content == "now I want gulab jamun"

    # Also works via reply text alone (no tool_traces)
    rows_text_only = [
        {"role": "user", "content": "order biryani"},
        {"role": "assistant", "content": "Your order has been placed successfully!"},
        {"role": "user", "content": "show desserts"},
    ]
    sliced_text, _ = slice_history_after_completed_order(rows_text_only)
    assert len(sliced_text) == 1
    assert sliced_text[0]["content"] == "show desserts"

    # 4. Empty live cart + 0 tool calls + fake receipt -> triggers guard and fails closed on stubborn retry
    fake_draft = (
        "Here is the updated cart: - Gulab Jamun ₹148. "
        "Delivery Fee: ₹35. Estimated Total: ₹183."
    )
    calls = 0
    emitted: list[str] = []

    class _FakeEmptyCartReceiptLLM:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _msgs):
            nonlocal calls
            calls += 1
            yield AIMessageChunk(content=fake_draft)

    with patch("app.agent.nodes.agent_reason.create_llm", return_value=_FakeEmptyCartReceiptLLM()):
        final_state = await genie_graph.ainvoke(
            {"messages": [HumanMessage(content="add gulab jamun")]},
            config={
                "recursion_limit": 14,
                "configurable": {
                    "thread_id": "t-empty-fake-receipt",
                    "user_profile": {"city": "Delhi"},
                    "cart_snapshot": {"is_empty": True, "items": []},
                    "sse_emit": lambda ev, data: (
                        emitted.append(str(data.get("delta", ""))) if ev == "token" else None
                    ),
                },
            },
        )
    assert calls == 2
    assert final_state["guard_retries"] == 1
    assert final_state["messages"][-1].content == FAIL_CLOSED_MESSAGES["fake_cart_receipt"]
    assert "".join(emitted) == FAIL_CLOSED_MESSAGES["fake_cart_receipt"]
    assert "₹183" not in final_state["messages"][-1].content
