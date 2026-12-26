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
    retry_msgs = [
        m.content
        for m in final_state["messages"]
        if isinstance(m, HumanMessage) and isinstance(m.content, str) and "GUARDRAIL RETRY:" in m.content
    ]
    assert len(retry_msgs) == 1
    assert "D0001" in retry_msgs[0]
    assert "Mysore Masala Dosa" in retry_msgs[0]
    assert '"quantity": 2' in retry_msgs[0]
    assert final_state["messages"][-1].content == followup_reply
    # Hallucinated draft reply tokens must not have been emitted; only the retry reply
    emitted_text = "".join(data.get("delta", "") for ev, data in emitted if ev == "token")
    assert hallucinated_reply not in emitted_text

    # 3. Capped at 1 retry per turn (never loops infinitely)
    state_after_retry = {
        **state_hallucinated,
        "cart_guard_retried": True,
    }
    assert should_trigger_cart_mutation_guard(state_after_retry) is False
    assert route_after_reason(state_after_retry) == "end"

    # 4. Does NOT trigger when add_to_cart actually succeeded in the current turn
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
