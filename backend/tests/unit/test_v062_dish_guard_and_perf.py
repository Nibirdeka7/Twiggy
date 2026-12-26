"""Unit regression tests for v0.6.2 dish-name guard, clean warnings, prompt caching, and caches."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.client.mcp_client import MCPSessionClient, clear_tools_cache
from app.agent.nodes.agent_reason import _trim_messages
from app.agent.prompts.builder import build_system_prompt_parts
from app.core.exceptions import DomainError
from app.repositories.group_repo import GroupRepository, clear_group_cache
from app.schemas.auth import UserContext
from app.services.cart_service import CartService
from app.services.confirmation_service import ConfirmationService
from app.services.restaurant_service import RestaurantService

_R009 = {
    "id": "R009",
    "name": "Punjabi Rasoi 9",
    "city": "Bengaluru",
    "cuisine": "North Indian",
    "description": "Authentic Punjabi food.",
    "lat": 12.968,
    "lng": 77.587,
    "rating": 4.6,
    "open_hours": "10:00-23:00",
    "is_open": True,
    "price_band": 2,
}

_R009_DISHES = [
    {
        "id": "D0215",
        "restaurant_id": "R009",
        "name": "Kadai Paneer (Combo)",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 4,
        "allergens": ["dairy"],
        "price": 409,
        "prep_minutes": 15,
        "rating": 3.0,
    },
    {
        "id": "D0219",
        "restaurant_id": "R009",
        "name": "Chole Bhature (Regular)",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 3,
        "allergens": ["gluten"],
        "price": 272,
        "prep_minutes": 18,
        "rating": 3.5,
    },
    {
        "id": "D0220",
        "restaurant_id": "R009",
        "name": "Chole Bhature (Combo)",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 2,
        "allergens": ["gluten"],
        "price": 341,
        "prep_minutes": 12,
        "rating": 3.4,
    },
]


class _FakeRestRepo:
    async def get_restaurant(self, restaurant_id: str) -> dict[str, Any] | None:
        return _R009 if restaurant_id == "R009" else None

    async def get_menu_dishes(
        self,
        *,
        restaurant_id: str,
        search_term: str | None = None,
        **_kwargs: Any,
    ) -> list[dict[str, Any]]:
        if restaurant_id != "R009":
            return []
        if not search_term:
            return list(_R009_DISHES)
        s = search_term.lower()
        return [d for d in _R009_DISHES if s in d["name"].lower()]

    async def get_dish_with_restaurant(self, restaurant_id: str, dish_id: str) -> dict[str, Any] | None:
        if restaurant_id != "R009":
            return None
        d = next((x for x in _R009_DISHES if x["id"] == dish_id), None)
        return {
            "restaurant_id": _R009["id"],
            "restaurant_name": _R009["name"],
            "restaurant_is_open": _R009["is_open"],
            "lat": _R009["lat"],
            "lng": _R009["lng"],
            "dish_id": d["id"] if d else None,
            "dish_name": d["name"] if d else None,
            "veg_type": d["veg_type"] if d else None,
            "jain_friendly": d["jain_friendly"] if d else None,
            "spice_level": d["spice_level"] if d else None,
            "allergens": d["allergens"] if d else None,
            "price": d["price"] if d else None,
            "prep_minutes": d["prep_minutes"] if d else None,
            "rating": d["rating"] if d else None,
        }


class _FakeCartRepo:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.db_calls = 0

    async def ensure_cart(self, _user_id: str) -> str:
        return "cart-1"

    async def get_cart_with_items(self, _user_id: str) -> list[dict[str, Any]]:
        return list(self.rows)

    async def get_cart_and_target(self, *, user_id: str, restaurant_id: str, dish_id: str) -> dict[str, Any]:
        self.db_calls += 1
        d = next((x for x in _R009_DISHES if x["id"] == dish_id), None)
        return {
            "cart_id": "cart-1",
            "current_restaurant_id": restaurant_id if self.rows else None,
            "current_restaurant_name": _R009["name"],
            "target_restaurant_id": _R009["id"],
            "target_restaurant_name": _R009["name"],
            "target_restaurant_is_open": True,
            "target_dish_id": d["id"] if d else None,
            "target_dish_name": d["name"] if d else None,
            "veg_type": d["veg_type"] if d else None,
            "jain_friendly": d["jain_friendly"] if d else None,
            "allergens": d["allergens"] if d else [],
        }

    async def upsert_item_atomic(
        self,
        *,
        restaurant_id: str,
        dish_id: str,
        quantity: int,
        **_kwargs: Any,
    ) -> None:
        d = next(x for x in _R009_DISHES if x["id"] == dish_id)
        self.rows = [
            {
                "cart_id": "cart-1",
                "item_id": "00000000-0000-0000-0000-000000000099",
                "restaurant_id": restaurant_id,
                "restaurant_name": _R009["name"],
                "restaurant_lat": _R009["lat"],
                "restaurant_lng": _R009["lng"],
                "dish_id": d["id"],
                "dish_name": d["name"],
                "veg_type": d["veg_type"],
                "jain_friendly": d["jain_friendly"],
                "spice_level": d["spice_level"],
                "allergens": d["allergens"],
                "unit_price_inr": d["price"],
                "quantity": quantity,
                "prep_minutes": d["prep_minutes"],
            }
        ]


def _veg_user() -> UserContext:
    return UserContext(
        user_id="u1",
        email="u1@example.com",
        name="Tester",
        city="Bengaluru",
        address="18 12th Main Road, Indiranagar, Bengaluru 560038",
        lat=12.968,
        lng=77.587,
        diet="veg",
        allergens=[],
        default_budget=500,
    )


@pytest.mark.asyncio
async def test_add_to_cart_rejects_mismatched_expected_dish_name_and_suggests_matches() -> None:
    cart_repo = _FakeCartRepo()
    svc = CartService(cart_repo, _FakeRestRepo())  # type: ignore[arg-type]

    with pytest.raises(DomainError) as exc_info:
        await svc.add_to_cart(
            _veg_user(),
            restaurant_id="R009",
            dish_id="D0215",
            quantity=2,
            expected_dish_name="Chole Bhature (Regular)",
        )

    err = exc_info.value
    assert err.code == "DISH_NAME_MISMATCH"
    assert err.status_code == 422
    assert "D0219" in err.message
    assert "Chole Bhature (Regular)" in err.message
    assert cart_repo.db_calls == 0  # Rejected from warm catalog cache before touching Neon PG!
    assert cart_repo.rows == []


@pytest.mark.asyncio
async def test_add_to_cart_without_expected_dish_name_remains_compatible() -> None:
    cart_repo = _FakeCartRepo()
    svc = CartService(cart_repo, _FakeRestRepo())  # type: ignore[arg-type]

    cart = await svc.add_to_cart(
        _veg_user(),
        restaurant_id="R009",
        dish_id="D0215",
        quantity=1,
        expected_dish_name=None,
    )
    assert cart.is_empty is False
    assert cart.items[0].dish_id == "D0215"
    assert cart.items[0].dish_name == "Kadai Paneer (Combo)"


@pytest.mark.asyncio
async def test_add_to_cart_rejects_variant_mismatch_combo_vs_regular() -> None:
    cart_repo = _FakeCartRepo()
    svc = CartService(cart_repo, _FakeRestRepo())  # type: ignore[arg-type]

    with pytest.raises(DomainError) as exc_info:
        await svc.add_to_cart(
            _veg_user(),
            restaurant_id="R009",
            dish_id="D0220",
            quantity=1,
            expected_dish_name="Chole Bhature (Regular)",
        )
    assert exc_info.value.code == "DISH_NAME_MISMATCH"


@pytest.mark.asyncio
async def test_get_menu_query_filters_matching_dishes_only() -> None:
    svc = RestaurantService(_FakeRestRepo())  # type: ignore[arg-type]
    menu = await svc.get_menu(_veg_user(), restaurant_id="R009", query="Chole Bhature")
    assert {d.id for d in menu.safe_dishes} == {"D0219", "D0220"}
    assert all("chole bhature" in d.name.lower() for d in menu.safe_dishes)


@pytest.mark.asyncio
async def test_cart_and_preview_warnings_contain_no_internal_instructions() -> None:
    class _FakeConfRepo:
        async def create_confirmation(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "id": kwargs["confirmation_id"],
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            }

        async def invalidate_active_confirmations(self, _uid: str) -> int:
            return 0

    cart_repo = _FakeCartRepo()
    rest_repo = _FakeRestRepo()
    cart_svc = CartService(cart_repo, rest_repo, confirmation_repo=_FakeConfRepo())  # type: ignore[arg-type]
    conf_svc = ConfirmationService(_FakeConfRepo(), cart_svc, rest_repo)  # type: ignore[arg-type]

    cart = await cart_svc.add_to_cart(_veg_user(), restaurant_id="R009", dish_id="D0219", quantity=10)
    assert cart.total_inr > 2000
    assert cart.requires_high_value_reconfirm is True
    assert cart.high_value_warning is not None
    assert "second confirmation" not in cart.high_value_warning.lower()
    assert "You MUST call" not in cart.high_value_warning
    assert "confirm_high_value=true" not in cart.high_value_warning

    preview = await conf_svc.preview_order(_veg_user())
    assert preview.requires_high_value_reconfirm is True
    assert preview.warning is not None
    assert "exceeds your ₹500 budget and the ₹2,000 high-value threshold" in preview.warning
    assert "second confirmation" not in preview.warning.lower()
    assert "You MUST call" not in preview.warning
    assert "confirm_high_value=true" not in preview.warning


def test_trim_messages_keeps_latest_six_human_turns_on_boundary() -> None:
    msgs = []
    for i in range(1, 9):
        msgs.append(HumanMessage(content=f"Turn {i}"))
        msgs.append(AIMessage(content="", tool_calls=[{"name": "view_cart", "args": {}, "id": f"c{i}"}]))
        msgs.append(ToolMessage(content="{}", tool_call_id=f"c{i}", name="view_cart"))
        msgs.append(AIMessage(content=f"Reply {i}"))

    trimmed = _trim_messages(msgs)
    assert isinstance(trimmed[0], HumanMessage)
    assert trimmed[0].content == "Turn 3"
    assert sum(1 for m in trimmed if isinstance(m, HumanMessage)) == 6


def test_build_system_prompt_parts_separates_static_and_dynamic() -> None:
    static_part, dynamic_part = build_system_prompt_parts(
        user_profile={"city": "Bengaluru"},
        cart_snapshot={"is_empty": True},
    )
    assert "Policies" in static_part
    assert "<user_profile>" not in static_part
    assert "<user_profile>" in dynamic_part
    assert "<live_cart>" in dynamic_part


@pytest.mark.asyncio
async def test_mcp_client_caches_tools_list_schemas() -> None:
    clear_tools_cache()
    calls = 0

    client = MCPSessionClient(http_client=None, url="http://example/mcp", bearer_token="tok")  # type: ignore[arg-type]

    async def _fake_post(method: str, params=None, **_kwargs):
        nonlocal calls
        calls += 1
        assert method == "tools/list"
        return {"tools": [{"name": "view_cart", "description": "View cart", "inputSchema": {}}]}

    client._post_rpc = _fake_post  # type: ignore[method-assign]
    t1 = await client.list_tools()
    t2 = await client.list_tools()
    assert len(t1) == 1 and len(t2) == 1
    assert calls == 1
    clear_tools_cache()


@pytest.mark.asyncio
async def test_group_repo_cache_skips_db_for_solo_cart() -> None:
    clear_group_cache()
    db_queries = 0

    class _FakeCursor:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def execute(self, _sql: str, _params=None):
            nonlocal db_queries
            db_queries += 1

        async def fetchall(self):
            return [{"cart_id": "group-cart-1"}]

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

    repo = GroupRepository(_FakePool())  # type: ignore[arg-type]
    assert await repo.get_active_group_context_for_cart("solo-cart-1") is None
    assert await repo.get_active_group_context_for_cart("solo-cart-2") is None
    assert db_queries == 1  # Hydrated cache ONCE, then skipped DB for solo carts!
    clear_group_cache()
