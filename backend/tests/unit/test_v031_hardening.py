"""Unit tests for v0.3.1 hardening fixes (thinking filter, ToolMessage compaction, catalog cache, pool)."""

from __future__ import annotations

import json

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from app.agent.nodes.agent_reason import compact_prior_tool_messages
from app.agent.nodes.post_tool_sync import post_tool_sync
from app.agent.prompts.policies import AGENT_POLICIES
from app.agent.runner import _format_exception_tree
from app.agent.utils.thinking_filter import (
    StreamingThinkingFilter,
    strip_thinking,
    strip_thinking_tags,
)
from app.core.exceptions import register_exception_handlers
from app.db.pool import check_connection_fast, create_pool
from app.mcp.server import search_restaurants
from app.repositories.restaurant_repo import RestaurantRepository, clear_catalog_cache
from app.schemas.auth import UserContext
from app.services.auth_service import TOKEN_CACHE_TTL_SECS
from app.services.restaurant_service import RestaurantService


def test_streaming_thinking_filter_handles_partial_boundaries() -> None:
    chunks = ["<thi", "nking>secret ", "plan</thin", "king>\n\nHello ", "ETA < 30 min!"]
    flt = StreamingThinkingFilter()
    out = "".join(flt.feed(c) for c in chunks) + flt.flush()
    assert out == "Hello ETA < 30 min!"

    # Char-by-char split with multiple blocks + unclosed tail
    text = "<THINKING>alpha</THINKING>Hi <thinking>beta</thinking>there!<thinking>dangling"
    flt2 = StreamingThinkingFilter()
    out2 = "".join(flt2.feed(ch) for ch in text) + flt2.flush()
    assert out2 == "Hi there!"

    assert strip_thinking_tags("<thinking>x\ny</thinking>Final reply") == "Final reply"
    assert strip_thinking("<thinking>a</thinking>Clean") == "Clean"
    assert strip_thinking_tags("Clean text with < 20 min ETA") == "Clean text with < 20 min ETA"


def test_compact_prior_tool_messages_preserves_current_turn_and_pairing() -> None:
    old_payload = json.dumps(
        {
            "restaurants": [
                {"id": f"R{i:03d}", "name": f"Rest {i}", "description": "x" * 200}
                for i in range(1, 10)
            ]
        }
    )
    prev_menu_payload = json.dumps(
        {"restaurant": {"id": "R001"}, "safe_dishes": [{"id": "D0001", "name": "Dosa"}] * 10}
    )
    current_payload = json.dumps({"status": "UPDATED", "cart": {"total_inr": 240}})

    messages = [
        HumanMessage(content="Find spicy veg"),
        AIMessage(content="", tool_calls=[{"name": "search_restaurants", "args": {}, "id": "call_1"}]),
        ToolMessage(content=old_payload, tool_call_id="call_1", name="search_restaurants"),
        AIMessage(content="Here are restaurants."),
        HumanMessage(content="Show menu for R001"),
        AIMessage(content="", tool_calls=[{"name": "get_menu", "args": {"restaurant_id": "R001"}, "id": "call_2"}]),
        ToolMessage(content=prev_menu_payload, tool_call_id="call_2", name="get_menu"),
        AIMessage(content="Here is the menu."),
        HumanMessage(content="Add D0001"),
        AIMessage(content="", tool_calls=[{"name": "add_to_cart", "args": {"dish_id": "D0001"}, "id": "call_3"}]),
        ToolMessage(content=current_payload, tool_call_id="call_3", name="add_to_cart"),
    ]
    compacted = compact_prior_tool_messages(messages)

    # Turn older than 2 human turns ago IS compacted, preserving tool_call_id & name
    old_tm = compacted[2]
    assert isinstance(old_tm, ToolMessage)
    assert old_tm.tool_call_id == "call_1"
    assert old_tm.name == "search_restaurants"
    assert len(old_tm.content) < 120
    assert "9 results" in old_tm.content

    # Immediately preceding human turn ToolMessage stays VERBATIM (no menu amnesia!)
    prev_tm = compacted[6]
    assert isinstance(prev_tm, ToolMessage)
    assert prev_tm.tool_call_id == "call_2"
    assert prev_tm.content == prev_menu_payload

    # Current turn ToolMessage stays verbatim
    current_tm = compacted[10]
    assert isinstance(current_tm, ToolMessage)
    assert current_tm.tool_call_id == "call_3"
    assert current_tm.content == current_payload

    # Original state list was NOT mutated
    assert messages[2].content == old_payload


@pytest.mark.asyncio
async def test_catalog_cache_loads_once_and_clears() -> None:
    clear_catalog_cache()
    db_calls = 0

    class _FakeCursor:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def execute(self, sql: str, _params=None):
            nonlocal db_calls
            db_calls += 1
            self._is_rest = "FROM restaurants" in sql

        async def fetchall(self):
            if self._is_rest:
                return [
                    {
                        "id": "R001",
                        "name": "Chaat Hub 1",
                        "city": "Bengaluru",
                        "cuisine": "Street Food",
                        "description": "Fresh.",
                        "lat": 12.97,
                        "lng": 77.59,
                        "rating": 4.7,
                        "open_hours": "10:00-23:00",
                        "is_open": True,
                        "price_band": 2,
                    }
                ]
            return [
                {
                    "id": "D0001",
                    "restaurant_id": "R001",
                    "name": "Masala Puri",
                    "veg_type": "veg",
                    "jain_friendly": False,
                    "spice_level": 3,
                    "allergens": [],
                    "price": 120,
                    "prep_minutes": 10,
                    "rating": 4.5,
                }
            ]

    class _FakeConn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def cursor(self):
            return _FakeCursor()

    class _FakePool:
        def connection(self):
            return _FakeConn()

    repo = RestaurantRepository(_FakePool())  # type: ignore[arg-type]
    r1 = await repo.search_open_restaurants(city="Bengaluru")
    r2 = await repo.get_menu_dishes(restaurant_id="R001")
    r3 = await repo.get_dish_with_restaurant("R001", "D0001")
    assert len(r1) == 1 and len(r2) == 1 and r3 is not None and r3["dish_id"] == "D0001"
    assert db_calls == 2  # Loaded restaurants + dishes ONCE total

    clear_catalog_cache()
    await repo.get_restaurant("R001")
    assert db_calls == 4  # Reloaded after clear_catalog_cache()
    clear_catalog_cache()


def test_token_ttl_pool_config_and_preview_policy() -> None:
    assert TOKEN_CACHE_TTL_SECS == 300.0
    pool = create_pool("postgresql://u:p@localhost/db")
    assert pool.min_size == 1
    assert pool.max_size == 4
    assert pool.reconnect_timeout >= 15.0
    assert pool._check is check_connection_fast
    assert "MUST call `preview_order` in that SAME turn" in AGENT_POLICIES
    assert "NEVER invent optional filter arguments" in AGENT_POLICIES
    assert "NEVER invent optional filter arguments" in (search_restaurants.__doc__ or "")
    assert "cuisine=\"Desserts\"" in AGENT_POLICIES
    assert "cuisine='Desserts'" in (search_restaurants.__doc__ or "")
    assert "sample_dishes" in AGENT_POLICIES
    assert "top 4–5 restaurants" in AGENT_POLICIES


@pytest.mark.asyncio
async def test_post_tool_sync_updates_memory_without_ui_cards() -> None:
    emitted: list[tuple[str, dict]] = []
    state = {
        "last_tool_messages": [
            {
                "name": "search_restaurants",
                "args": {},
                "status": "ok",
                "latency_ms": 12,
                "content": json.dumps(
                    {
                        "restaurants": [
                            {
                                "id": "R001",
                                "name": "Chaat Hub 1",
                                "cuisine": "Street Food",
                                "rating": 4.7,
                                "eta_mins": 21,
                                "open_hours": "10:00-23:00",
                                "matching_safe_dishes_count": 10,
                                "min_safe_dish_price": 120,
                                "sample_dishes": [
                                    {
                                        "id": "D0001",
                                        "name": "Mysore Masala Dosa",
                                        "price": 240,
                                        "spice_level": 4,
                                        "jain_friendly": False,
                                    }
                                ],
                                "injection_sanitized": False,
                            }
                        ]
                    }
                ),
            },
            {
                "name": "get_menu",
                "args": {"restaurant_id": "R001"},
                "status": "ok",
                "latency_ms": 8,
                "content": json.dumps(
                    {
                        "restaurant": {"id": "R001", "name": "Chaat Hub 1"},
                        "safe_dishes": [
                            {
                                "id": "D0001",
                                "restaurant_id": "R001",
                                "name": "Mysore Masala Dosa",
                                "price": 240,
                                "spice_level": 4,
                                "veg_type": "veg",
                                "jain_friendly": False,
                                "prep_minutes": 10,
                                "rating": 4.5,
                                "allergens": [],
                            }
                        ],
                    }
                ),
            },
        ]
    }
    updates = await post_tool_sync(
        state,
        {"configurable": {"sse_emit": lambda ev, data: emitted.append((ev, data))}},
    )
    tool_ends = [payload for ev, payload in emitted if ev == "tool_end"]
    assert len(tool_ends) == 2
    assert "ui_cards" not in tool_ends[0]
    assert "ui_cards" not in tool_ends[1]
    assert updates["last_shown_restaurants"][0]["id"] == "R001"
    assert updates["selected_restaurant_id"] == "R001"
    assert updates["last_shown_dishes"][0]["id"] == "D0001"


def test_db_unavailable_exception_handlers_return_503() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/pool-timeout")
    async def _pool_timeout():
        raise PoolTimeout("timed out")

    @app.get("/op-error")
    async def _op_error():
        raise psycopg.OperationalError("connection closed")

    client = TestClient(app, raise_server_exceptions=False)
    for path in ("/pool-timeout", "/op-error"):
        resp = client.get(path)
        assert resp.status_code == 503
        body = resp.json()
        assert body["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_exception_group_recursive_unpacking() -> None:
    eg = ExceptionGroup("outer", [ExceptionGroup("inner", [RuntimeError("boom")])])
    formatted = _format_exception_tree(eg)
    assert "RuntimeError: boom" in formatted


@pytest.mark.asyncio
async def test_search_restaurants_blocked_reason_and_multiword_fallback() -> None:
    class _FakeRepo:
        _rests = [
            {
                "id": "R001",
                "name": "Spice Kitchen",
                "city": "Pune",
                "cuisine": "North Indian",
                "description": "Fresh.",
                "lat": 18.51,
                "lng": 73.87,
                "rating": 4.5,
                "open_hours": "10:00-23:00",
                "is_open": True,
                "price_band": 2,
            }
        ]
        _dishes = [
            {
                "id": "D001",
                "restaurant_id": "R001",
                "name": "Prawn Curry",
                "veg_type": "nonveg",
                "jain_friendly": False,
                "spice_level": 3,
                "allergens": ["shellfish"],
                "price": 320,
                "prep_minutes": 15,
                "rating": 4.4,
            },
            {
                "id": "D002",
                "restaurant_id": "R001",
                "name": "Paneer Butter Masala",
                "veg_type": "veg",
                "jain_friendly": False,
                "spice_level": 2,
                "allergens": ["dairy"],
                "price": 260,
                "prep_minutes": 14,
                "rating": 4.6,
            },
        ]

        async def search_open_restaurants(self, *, city: str, query=None, **_kwargs):
            q = query.lower() if query else None
            out = []
            for r in self._rests:
                if r["city"].lower() != city.lower():
                    continue
                if q and q not in r["name"].lower() and q not in r["cuisine"].lower():
                    if not any(q in d["name"].lower() for d in self._dishes if d["restaurant_id"] == r["id"]):
                        continue
                out.append(r)
            return out

        async def get_dishes_for_restaurants(self, ids: list[str]):
            return [d for d in self._dishes if d["restaurant_id"] in ids]

    svc = RestaurantService(_FakeRepo())  # type: ignore[arg-type]

    # Case 1: Shellfish allergy searching "prawn curry" -> explains blocked_by_allergens + blocked_reason
    shellfish_user = UserContext(
        user_id="u1",
        email="u1@x.com",
        name="U1",
        city="Pune",
        lat=18.51,
        lng=73.87,
        diet="nonveg",
        allergens=["shellfish"],
    )
    res_blocked = await svc.search_restaurants(shellfish_user, query="prawn curry")
    assert res_blocked.count == 0
    assert res_blocked.blocked_by_allergens == ["shellfish"]
    assert res_blocked.blocked_reason is not None and "shellfish" in res_blocked.blocked_reason

    # Case 2: Multi-word "paneer biryani" in city with Paneer Butter Masala -> token fallback matches D002
    veg_user = UserContext(
        user_id="u2",
        email="u2@x.com",
        name="U2",
        city="Pune",
        lat=18.51,
        lng=73.87,
        diet="veg",
        allergens=[],
    )
    res_fallback = await svc.search_restaurants(veg_user, query="paneer biryani")
    assert res_fallback.count == 1
    assert res_fallback.restaurants[0].id == "R001"
    assert res_fallback.fallback_note is not None and "paneer" in res_fallback.fallback_note.lower()
    assert res_fallback.restaurants[0].sample_dishes == [
        {
            "id": "D002",
            "name": "Paneer Butter Masala",
            "price": 260,
            "spice_level": 2,
            "jain_friendly": False,
        }
    ]


@pytest.mark.asyncio
async def test_cart_out_high_value_warning_over_2000() -> None:
    from app.services.cart_service import CartService

    rows_store: list[dict] = []

    class _FakeCartRepo:
        async def ensure_cart(self, _user_id: str) -> str:
            return "cart-1"

        async def get_cart_with_items(self, _user_id: str):
            return list(rows_store)

        async def get_cart_and_target(self, *, user_id: str, restaurant_id: str, dish_id: str):
            return {
                "cart_id": "cart-1",
                "current_restaurant_id": restaurant_id if rows_store else None,
                "current_restaurant_name": "Spice Express",
                "target_restaurant_id": restaurant_id,
                "target_restaurant_name": "Spice Express",
                "target_restaurant_is_open": True,
                "target_dish_id": dish_id,
                "target_dish_name": "Kadai Paneer",
                "veg_type": "veg",
                "jain_friendly": False,
                "spice_level": 3,
                "allergens": [],
            }

        async def upsert_item_atomic(self, *, restaurant_id: str, dish_id: str, quantity: int, **_kwargs):
            rows_store.clear()
            if quantity > 0:
                rows_store.append(
                    {
                        "item_id": "00000000-0000-0000-0000-000000000001",
                        "restaurant_id": restaurant_id,
                        "restaurant_name": "Spice Express",
                        "restaurant_lat": 18.51,
                        "restaurant_lng": 73.87,
                        "dish_id": dish_id,
                        "dish_name": "Kadai Paneer",
                        "veg_type": "veg",
                        "jain_friendly": False,
                        "spice_level": 3,
                        "allergens": [],
                        "unit_price_inr": 1980,
                        "quantity": quantity,
                        "prep_minutes": 10,
                    }
                )

    class _FakeRestRepo:
        pass

    svc = CartService(_FakeCartRepo(), _FakeRestRepo())  # type: ignore[arg-type]
    user = UserContext(
        user_id="u1",
        email="u1@x.com",
        name="U1",
        city="Pune",
        lat=18.51,
        lng=73.87,
        diet="veg",
        allergens=[],
        default_budget=400,
    )

    empty = await svc.view_cart(user)
    assert empty.requires_high_value_reconfirm is False
    assert empty.high_value_warning is None

    # 1 * 1980 + 20 fee = 2000 (exact threshold -> NOT > 2000, no high-value warning)
    normal = await svc.add_to_cart(user, restaurant_id="R001", dish_id="D001", quantity=1, mode="set")
    assert normal.total_inr == 2000
    assert normal.requires_high_value_reconfirm is False
    assert normal.high_value_warning is None

    # 2 * 1980 + 20 fee = 3980 (> 2000 threshold -> sets requires_high_value_reconfirm & high_value_warning)
    hv_add = await svc.add_to_cart(user, restaurant_id="R001", dish_id="D001", quantity=2, mode="set")
    hv_view = await svc.view_cart(user)
    expected_msg = (
        "Total ₹3980 exceeds the ₹2,000 high-value threshold; "
        "call preview_order now so the user can review and confirm."
    )
    for out in (hv_add, hv_view):
        assert out.total_inr == 3980
        assert out.over_budget is True
        assert out.requires_high_value_reconfirm is True
        assert out.high_value_warning == expected_msg
        assert "second confirmation" not in (out.high_value_warning or "").lower()
        assert "You MUST call" not in (out.high_value_warning or "")
        assert "confirm_high_value=true" not in (out.high_value_warning or "")

    assert "CRITICAL >₹2,000 RULE" in AGENT_POLICIES
