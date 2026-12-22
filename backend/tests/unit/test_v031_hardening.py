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
from app.agent.prompts.policies import AGENT_POLICIES
from app.agent.utils.thinking_filter import StreamingThinkingFilter, strip_thinking_tags
from app.core.exceptions import register_exception_handlers
from app.db.pool import create_pool
from app.repositories.restaurant_repo import RestaurantRepository, clear_catalog_cache
from app.services.auth_service import TOKEN_CACHE_TTL_SECS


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
    assert strip_thinking_tags("Clean text with < 20 min ETA") == "Clean text with < 20 min ETA"


def test_compact_prior_tool_messages_preserves_current_turn_and_pairing() -> None:
    big_payload = json.dumps(
        {
            "restaurants": [
                {"id": f"R{i:03d}", "name": f"Rest {i}", "description": "x" * 200}
                for i in range(1, 10)
            ]
        }
    )
    current_payload = json.dumps({"restaurant": {"id": "R001"}, "safe_dishes": [{"id": "D0001"}] * 5})

    messages = [
        HumanMessage(content="Find spicy veg"),
        AIMessage(content="", tool_calls=[{"name": "search_restaurants", "args": {}, "id": "call_1"}]),
        ToolMessage(content=big_payload, tool_call_id="call_1", name="search_restaurants"),
        AIMessage(content="Here are restaurants."),
        HumanMessage(content="Show menu for R001"),
        AIMessage(content="", tool_calls=[{"name": "get_menu", "args": {"restaurant_id": "R001"}, "id": "call_2"}]),
        ToolMessage(content=current_payload, tool_call_id="call_2", name="get_menu"),
    ]
    compacted = compact_prior_tool_messages(messages)

    # Prior turn ToolMessage is compacted, keeping tool_call_id and name intact
    prior_tm = compacted[2]
    assert isinstance(prior_tm, ToolMessage)
    assert prior_tm.tool_call_id == "call_1"
    assert prior_tm.name == "search_restaurants"
    assert len(prior_tm.content) < 120
    assert "9 results" in prior_tm.content

    # Current turn ToolMessage stays verbatim
    current_tm = compacted[6]
    assert isinstance(current_tm, ToolMessage)
    assert current_tm.tool_call_id == "call_2"
    assert current_tm.content == current_payload

    # Original state list was NOT mutated
    assert messages[2].content == big_payload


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
    assert pool.min_size == 2
    assert pool.reconnect_timeout == 15.0
    assert pool._check is AsyncConnectionPool.check_connection
    assert "MUST call `preview_order` in that SAME turn" in AGENT_POLICIES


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
