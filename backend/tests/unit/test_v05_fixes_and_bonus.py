"""Unit tests for v0.5 fixes (missing cuisine, grounded dish_id gate, empty preview guard) and bonus features."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from langchain_core.messages import AIMessage

from app.agent.nodes.mcp_tool_executor import mcp_tool_executor
from app.agent.nodes.post_tool_sync import post_tool_sync
from app.agent.prompts.builder import build_system_prompt
from app.agent.prompts.policies import AGENT_POLICIES
from app.core.exceptions import DomainError
from app.schemas.auth import UserContext
from app.schemas.cart import CartOut
from app.schemas.group import AddGroupItemRequest
from app.services.group_service import GroupService, compute_combined_allergens
from app.services.restaurant_service import RestaurantService
from app.services.weather_service import (
    WeatherService,
    clear_weather_cache,
    get_ist_meal_slot,
)

_IST = timezone(timedelta(hours=5, minutes=30))


@pytest.mark.asyncio
async def test_search_restaurants_missing_cuisine_in_chennai_returns_unavailable_reason() -> None:
    class _FakeRepo:
        _rests = [
            {
                "id": "R090",
                "name": "Tiffin Junction 90",
                "city": "Chennai",
                "cuisine": "South Indian",
                "description": "Fresh.",
                "lat": 13.06,
                "lng": 80.27,
                "rating": 4.2,
                "open_hours": "10:00-23:00",
                "is_open": True,
                "price_band": 2,
            },
            {
                "id": "R012",
                "name": "Desi House 12",
                "city": "Chennai",
                "cuisine": "Biryani",
                "description": "Fresh.",
                "lat": 13.07,
                "lng": 80.27,
                "rating": 3.9,
                "open_hours": "10:00-23:00",
                "is_open": True,
                "price_band": 2,
            },
            {
                "id": "R007",
                "name": "Sweet Hub Bengaluru",
                "city": "Bengaluru",
                "cuisine": "Desserts",
                "description": "Fresh.",
                "lat": 12.97,
                "lng": 77.59,
                "rating": 4.5,
                "open_hours": "10:00-23:00",
                "is_open": True,
                "price_band": 2,
            },
        ]

        async def search_open_restaurants(self, *, city: str, cuisine: str | None = None, **_kw):
            return [
                r
                for r in self._rests
                if r["is_open"]
                and r["city"].lower() == city.lower()
                and (not cuisine or cuisine.lower() in r["cuisine"].lower())
            ]

        async def get_open_cuisines_in_city(self, city: str) -> list[str]:
            return sorted(
                {r["cuisine"] for r in self._rests if r["is_open"] and r["city"].lower() == city.lower()}
            )

        async def get_dishes_for_restaurants(self, _ids: list[str]):
            return []

    svc = RestaurantService(_FakeRepo())  # type: ignore[arg-type]
    user = UserContext(
        user_id="u1",
        email="u1@example.com",
        name="Chennai User",
        city="Chennai",
        lat=13.06893,
        lng=80.27467,
        diet="veg",
        allergens=["peanut"],
    )
    res = await svc.search_restaurants(user, cuisine="Desserts")
    assert res.count == 0
    assert res.blocked_reason is None
    assert res.available_cuisines_in_city == ["Biryani", "South Indian"]
    assert res.unavailable_reason is not None
    assert "Desserts" in res.unavailable_reason
    assert "Chennai" in res.unavailable_reason
    assert "not due to your dietary restrictions" in res.unavailable_reason
    assert "Biryani, South Indian" in res.unavailable_reason


@pytest.mark.asyncio
async def test_grounded_dish_id_gate_blocks_hallucinated_dish_and_tracks_known_safe_dishes() -> None:
    # 1. post_tool_sync populates known_safe_dishes from sample_dishes and get_menu
    sync_state = {
        "last_tool_messages": [
            {
                "name": "search_restaurants",
                "args": {},
                "status": "ok",
                "latency_ms": 10,
                "content": json.dumps(
                    {
                        "restaurants": [
                            {
                                "id": "R108",
                                "name": "Test Rest",
                                "cuisine": "South Indian",
                                "rating": 4.2,
                                "eta_mins": 20,
                                "min_safe_dish_price": 180,
                                "sample_dishes": [
                                    {"id": "D2680", "name": "Idli", "price": 180, "spice_level": 1, "jain_friendly": True}
                                ],
                            }
                        ]
                    }
                ),
            }
        ]
    }
    updates = await post_tool_sync(sync_state, {"configurable": {}})
    assert updates["known_safe_dishes"] == {"R108": ["D2680"]}

    # 2. Hallucinated D0601 for R108 is blocked locally WITHOUT calling /mcp
    ai_hallucinated = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "add_to_cart",
                "args": {"restaurant_id": "R108", "dish_id": "D0601", "quantity": 1},
                "id": "call_bad",
            }
        ],
    )
    mock_session = AsyncMock()
    res_blocked = await mcp_tool_executor(
        {
            "messages": [ai_hallucinated],
            "known_safe_dishes": updates["known_safe_dishes"],
            "cart_snapshot": {"is_empty": True, "items": []},
            "turn_tool_steps": 0,
        },
        {"configurable": {"mcp_session": mock_session}},
    )
    mock_session.call_tool.assert_not_awaited()
    assert res_blocked["last_tool_messages"][0]["status"] == "blocked"
    assert "D0601" in res_blocked["last_tool_messages"][0]["error"]
    assert "get_menu(restaurant_id='R108')" in res_blocked["last_tool_messages"][0]["error"]

    # 3. Verified D2680 proceeds to MCP normally
    mock_session.call_tool.return_value = (json.dumps({"status": "UPDATED", "cart": {"is_empty": False, "items": []}}), False)
    ai_verified = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "add_to_cart",
                "args": {"restaurant_id": "R108", "dish_id": "D2680", "quantity": 1},
                "id": "call_ok",
            }
        ],
    )
    res_ok = await mcp_tool_executor(
        {
            "messages": [ai_verified],
            "known_safe_dishes": updates["known_safe_dishes"],
            "cart_snapshot": {"is_empty": True, "items": []},
            "turn_tool_steps": 0,
        },
        {"configurable": {"mcp_session": mock_session}},
    )
    mock_session.call_tool.assert_awaited_once()
    assert res_ok["last_tool_messages"][0]["status"] == "ok"


@pytest.mark.asyncio
async def test_empty_cart_preview_order_guard_blocks_before_mcp() -> None:
    ai_preview = AIMessage(
        content="",
        tool_calls=[{"name": "preview_order", "args": {}, "id": "call_prev"}],
    )
    mock_session = AsyncMock()
    res = await mcp_tool_executor(
        {
            "messages": [ai_preview],
            "known_safe_dishes": {},
            "cart_snapshot": {"is_empty": True, "items": []},
            "turn_tool_steps": 0,
        },
        {"configurable": {"mcp_session": mock_session}},
    )
    mock_session.call_tool.assert_not_awaited()
    assert res["last_tool_messages"][0]["status"] == "blocked"
    assert "Cart is currently empty" in res["last_tool_messages"][0]["error"]


@pytest.mark.asyncio
async def test_weather_service_meal_slots_and_graceful_fallback() -> None:
    assert get_ist_meal_slot(datetime(2026, 12, 22, 8, 0, tzinfo=_IST)) == "Breakfast"
    assert get_ist_meal_slot(datetime(2026, 12, 22, 13, 0, tzinfo=_IST)) == "Lunch"
    assert get_ist_meal_slot(datetime(2026, 12, 22, 17, 30, tzinfo=_IST)) == "Evening Snacks"
    assert get_ist_meal_slot(datetime(2026, 12, 22, 21, 0, tzinfo=_IST)) == "Dinner"
    assert get_ist_meal_slot(datetime(2026, 12, 22, 1, 0, tzinfo=_IST)) == "Late Night"

    clear_weather_cache()

    async def _fail_get(*_args, **_kwargs):
        raise httpx.ConnectTimeout("timeout")

    fake_client = AsyncMock(spec=httpx.AsyncClient)
    fake_client.get.side_effect = _fail_get
    svc = WeatherService(http_client=fake_client)
    user = UserContext(
        user_id="u1",
        email="u1@example.com",
        name="U1",
        city="Chennai",
        lat=13.06893,
        lng=80.27467,
        diet="veg",
        allergens=[],
    )
    ctx = await svc.get_context(
        user,
        available_cuisines=["Biryani", "South Indian"],
        now=datetime(2026, 12, 22, 20, 0, tzinfo=_IST),
    )
    assert ctx["city"] == "Chennai"
    assert ctx["meal_slot"] == "Dinner"
    assert ctx["is_fallback"] is True
    assert "Desserts" not in ctx["suggestion_prompt"]
    assert "Desserts" not in ctx["badge_text"]

    # Prompt builder injects <weather_and_time>
    prompt = build_system_prompt(
        user_profile={"city": "Chennai", "diet": "veg"},
        cart_snapshot={"is_empty": True},
        weather_time_context=ctx,
    )
    assert "<weather_and_time>" in prompt
    assert "ZERO DIET VIOLATIONS IN PROSE" in AGENT_POLICIES


@pytest.mark.asyncio
async def test_group_order_union_of_allergens_blocks_lemon_rice_with_peanut() -> None:
    session_row = {
        "id": "sess-1",
        "code": "TWIG-4821",
        "host_user_id": "host-1",
        "host_email": "host@example.com",
        "host_name": "Host",
        "city": "Chennai",
        "address": "",
        "lat": 13.06,
        "lng": 80.27,
        "host_diet": "veg",
        "host_allergens": [],
        "host_budget": 1000,
        "cart_id": "cart-1",
        "current_restaurant_id": None,
        "current_restaurant_name": None,
        "is_active": True,
        "expires_at": datetime.now(timezone.utc) + timedelta(hours=2),
        "db_now": datetime.now(timezone.utc),
    }
    participants = [
        {
            "id": "p-1",
            "display_name": "Rohit",
            "diet": "veg",
            "allergens": ["peanut"],
            "joined_at": datetime.now(timezone.utc),
        }
    ]
    assert compute_combined_allergens([], participants) == ["peanut"]

    class _FakeGroupRepo:
        async def get_session_by_code(self, _code: str):
            return session_row

        async def list_participants(self, _sid: str):
            return participants

    class _FakeCartRepo:
        def __init__(self) -> None:
            self.last_upsert: dict | None = None

        async def get_cart_and_target(self, *, restaurant_id: str, dish_id: str, **_kw):
            if dish_id == "D_LEMON":
                return {
                    "cart_id": "cart-1",
                    "current_restaurant_id": None,
                    "current_restaurant_name": None,
                    "target_restaurant_id": restaurant_id,
                    "target_restaurant_name": "Tiffin Junction",
                    "target_restaurant_is_open": True,
                    "target_dish_id": "D_LEMON",
                    "target_dish_name": "Lemon Rice",
                    "veg_type": "veg",
                    "jain_friendly": False,
                    "allergens": ["peanut"],
                }
            return {
                "cart_id": "cart-1",
                "current_restaurant_id": None,
                "current_restaurant_name": None,
                "target_restaurant_id": restaurant_id,
                "target_restaurant_name": "Tiffin Junction",
                "target_restaurant_is_open": True,
                "target_dish_id": "D_IDLI",
                "target_dish_name": "Idli",
                "veg_type": "veg",
                "jain_friendly": True,
                "allergens": [],
            }

        async def upsert_item_atomic(self, **kwargs):
            self.last_upsert = kwargs

    class _FakeCartService:
        async def view_cart(self, _user):
            return CartOut(is_empty=True, user_budget_inr=1000)

    class _FakeRestRepo:
        async def search_open_restaurants(self, **_kw):
            return []

        async def get_dishes_for_restaurants(self, _ids):
            return []

    class _FakeConfRepo:
        invalidated = 0

        async def invalidate_active_confirmations(self, _uid: str):
            self.invalidated += 1
            return 1

    fake_cart_repo = _FakeCartRepo()
    fake_conf_repo = _FakeConfRepo()
    svc = GroupService(
        group_repo=_FakeGroupRepo(),  # type: ignore[arg-type]
        cart_repo=fake_cart_repo,  # type: ignore[arg-type]
        cart_service=_FakeCartService(),  # type: ignore[arg-type]
        restaurant_repo=_FakeRestRepo(),  # type: ignore[arg-type]
        confirmation_repo=fake_conf_repo,  # type: ignore[arg-type]
    )

    with pytest.raises(DomainError) as exc_info:
        await svc.add_group_item(
            "TWIG-4821",
            AddGroupItemRequest(
                participant_name="Rohit",
                restaurant_id="R090",
                dish_id="D_LEMON",
                quantity=1,
            ),
        )
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "GUARDRAIL_GROUP_ALLERGEN_CONFLICT"
    assert exc_info.value.details["allergen"] == "peanut"
    assert fake_cart_repo.last_upsert is None

    # Safe dish succeeds, tags added_by_name="Rohit", and invalidates active confirmations
    await svc.add_group_item(
        "TWIG-4821",
        AddGroupItemRequest(
            participant_name="Rohit",
            restaurant_id="R090",
            dish_id="D_IDLI",
            quantity=2,
        ),
    )
    assert fake_cart_repo.last_upsert is not None
    assert fake_cart_repo.last_upsert["added_by_name"] == "Rohit"
    assert fake_conf_repo.invalidated == 1


@pytest.mark.asyncio
async def test_group_checkout_nibir_egg_biryani_and_host_veg_strict() -> None:
    from app.schemas.cart import CartItemOut
    from app.services.confirmation_service import (
        ConfirmationService,
        compute_cart_hash,
        resolve_checkout_item_policy,
    )
    from app.services.order_service import OrderService

    host = UserContext(
        user_id="host-veg",
        email="host@example.com",
        name="Host",
        city="Chennai",
        address="75 Khader Nawaz Khan Road, Chennai 600006",
        lat=13.06,
        lng=80.27,
        diet="veg",
        allergens=[],
        default_budget=1500,
    )
    group_ctx = {
        "session_id": "sess-nibir",
        "code": "TWIG-9999",
        "host_name": "Host",
        "participants": {"Nibir": "eggetarian"},
        "combined_allergens": ["peanut"],
    }

    # Verify policy resolution prevents spoofing and keeps allergens table-wide
    assert resolve_checkout_item_policy(
        host_diet="veg",
        host_allergens=[],
        added_by_name="Nibir",
        group_ctx=group_ctx,
    ) == ("eggetarian", ["peanut"])
    assert resolve_checkout_item_policy(
        host_diet="veg",
        host_allergens=[],
        added_by_name="Spoofer",
        group_ctx=group_ctx,
    ) == ("veg", ["peanut"])
    assert resolve_checkout_item_policy(
        host_diet="veg",
        host_allergens=[],
        added_by_name=None,
        group_ctx=group_ctx,
    ) == ("veg", ["peanut"])

    egg_item = CartItemOut(
        item_id="00000000-0000-0000-0000-000000000010",
        dish_id="D2678",
        dish_name="Egg Biryani",
        veg_type="egg",
        jain_friendly=False,
        spice_level=3,
        allergens=["egg"],
        unit_price_inr=260,
        quantity=1,
        line_total_inr=260,
        prep_minutes=15,
        added_by_name="Nibir",
    )

    class _FakeCartSvc:
        def __init__(self, item: CartItemOut) -> None:
            self._item = item

        async def view_cart(self, _u):
            return CartOut(
                is_empty=False,
                cart_id="cart-g1",
                restaurant_id="R108",
                restaurant_name="Test Biryani",
                items=[self._item],
                subtotal_inr=260,
                delivery_fee_inr=20,
                total_inr=280,
                user_budget_inr=1500,
                eta_mins=20,
            )

    class _FakeRestRepo:
        async def get_restaurant(self, rid: str):
            return {"id": rid, "name": "Test Biryani", "is_open": True}

    class _FakeConfRepo:
        async def create_confirmation(self, **kw):
            return {
                "id": kw["confirmation_id"],
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            }

    class _FakeGroupRepo:
        async def get_active_group_context_for_cart(self, _cid: str, host_allergens=None):
            return group_ctx

    # Test 1: Host previews Nibir's Egg Biryani -> SUCCEEDS!
    conf_svc = ConfirmationService(
        confirmation_repo=_FakeConfRepo(),  # type: ignore[arg-type]
        cart_service=_FakeCartSvc(egg_item),  # type: ignore[arg-type]
        restaurant_repo=_FakeRestRepo(),  # type: ignore[arg-type]
        group_repo=_FakeGroupRepo(),  # type: ignore[arg-type]
    )
    preview = await conf_svc.preview_order(host)
    assert preview.items[0].added_by_name == "Nibir"
    assert preview.total_inr == 280

    # Test 1b: place_order passes Nibir's Egg Biryani, preserves added_by_name, and links placed_order_id
    executed_sql: list[tuple[str, tuple | None]] = []

    class _FakeTxCursor:
        def __init__(self) -> None:
            self._last_sql = ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def execute(self, sql: str, params=None):
            self._last_sql = " ".join(sql.split())
            executed_sql.append((self._last_sql, params))

        async def fetchone(self):
            s = self._last_sql
            now = datetime.now(timezone.utc)
            if "FROM order_confirmations" in s:
                return {
                    "id": preview.confirmation_id,
                    "user_id": host.user_id,
                    "restaurant_id": "R108",
                    "cart_hash": compute_cart_hash("R108", [("D2678", 1, 260)]),
                    "subtotal_inr": 260,
                    "delivery_fee_inr": 20,
                    "total_inr": 280,
                    "eta_mins": 20,
                    "used_at": None,
                    "expires_at": now + timedelta(minutes=5),
                    "db_now": now,
                }
            if "FROM carts" in s:
                return {"id": "cart-g1", "restaurant_id": "R108"}
            if "FROM restaurants" in s:
                return {"id": "R108", "name": "Test Biryani", "is_open": True}
            if "FROM group_sessions gs" in s:
                return {
                    "id": "sess-nibir",
                    "code": "TWIG-9999",
                    "host_name": "Host",
                    "host_allergens": [],
                }
            if "INSERT INTO orders" in s:
                return {
                    "id": "00000000-0000-0000-0000-000000000999",
                    "user_id": host.user_id,
                    "restaurant_id": "R108",
                    "status": "PLACED",
                    "subtotal_inr": 260,
                    "delivery_fee_inr": 20,
                    "total_inr": 280,
                    "eta_mins": 20,
                    "delivery_address": "",
                    "created_at": now,
                    "updated_at": now,
                }
            return None

        async def fetchall(self):
            if "FROM cart_items ci" in self._last_sql:
                return [
                    {
                        "dish_id": "D2678",
                        "quantity": 1,
                        "added_by_name": "Nibir",
                        "dish_name": "Egg Biryani",
                        "veg_type": "egg",
                        "jain_friendly": False,
                        "allergens": ["egg"],
                        "unit_price_inr": 260,
                        "restaurant_id": "R108",
                    }
                ]
            if "FROM group_participants" in self._last_sql:
                return [{"display_name": "Nibir", "diet": "eggetarian", "allergens": ["peanut"]}]
            return []

    class _FakeTx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    class _FakeConn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        def transaction(self):
            return _FakeTx()

        def cursor(self):
            return _FakeTxCursor()

    class _FakePool:
        def connection(self):
            return _FakeConn()

    from app.repositories.order_repo import OrderRepository

    order_svc = OrderService(OrderRepository(_FakePool()))  # type: ignore[arg-type]
    placed = await order_svc.place_order(host, confirmation_id=preview.confirmation_id)
    assert placed.items[0].added_by_name == "Nibir"
    assert any(
        "UPDATE group_sessions SET placed_order_id = %s, is_active = FALSE WHERE id = %s" in sql
        and params == ("00000000-0000-0000-0000-000000000999", "sess-nibir")
        for sql, params in executed_sql
    )
    assert any(
        "INSERT INTO order_items (order_id, dish_id, dish_name, unit_price_inr, quantity, added_by_name)" in sql
        and params is not None
        and params[-1] == "Nibir"
        for sql, params in executed_sql
    )

    # Test 2: Veg host adding Egg Biryani directly (added_by_name=None) STILL fails GUARDRAIL_DIET_VIOLATION
    solo_egg = egg_item.model_copy(update={"added_by_name": None})
    solo_conf_svc = ConfirmationService(
        confirmation_repo=_FakeConfRepo(),  # type: ignore[arg-type]
        cart_service=_FakeCartSvc(solo_egg),  # type: ignore[arg-type]
        restaurant_repo=_FakeRestRepo(),  # type: ignore[arg-type]
        group_repo=_FakeGroupRepo(),  # type: ignore[arg-type]
    )
    with pytest.raises(DomainError) as exc_info:
        await solo_conf_svc.preview_order(host)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "GUARDRAIL_DIET_VIOLATION"


@pytest.mark.asyncio
async def test_group_guest_self_edit_blocks_other_guests_with_403_and_splits_exact() -> None:
    from app.schemas.group import PatchGroupItemRequest
    from app.services.group_service import compute_per_person_split

    item_uuid = "00000000-0000-0000-0000-000000000123"
    session_row = {
        "id": "sess-edit",
        "code": "TWIG-5555",
        "host_user_id": "host-1",
        "host_email": "host@example.com",
        "host_name": "Host",
        "city": "Chennai",
        "address": "",
        "lat": 13.06,
        "lng": 80.27,
        "host_diet": "veg",
        "host_allergens": [],
        "host_budget": 1000,
        "cart_id": "cart-edit",
        "current_restaurant_id": "R108",
        "current_restaurant_name": "Test Kitchen",
        "placed_order_id": None,
        "is_active": True,
        "expires_at": datetime.now(timezone.utc) + timedelta(hours=2),
        "db_now": datetime.now(timezone.utc),
    }

    class _FakeGroupRepo:
        async def get_session_by_code(self, _c: str):
            return session_row

        async def list_participants(self, _sid: str):
            return []

    class _FakeCartRepo:
        def __init__(self) -> None:
            self.updated: dict | None = None

        async def get_item_for_user(self, *, item_id: str, user_id: str):
            return {
                "item_id": item_id,
                "cart_id": "cart-edit",
                "restaurant_id": "R108",
                "dish_id": "D2678",
                "quantity": 1,
                "added_by_name": "Nibir",
            }

        async def upsert_item_atomic(self, **kw):
            self.updated = kw

    class _FakeCartSvc:
        async def view_cart(self, _u):
            return CartOut(is_empty=True, user_budget_inr=1000)

    class _FakeRestRepo:
        async def search_open_restaurants(self, **_kw):
            return []

        async def get_dishes_for_restaurants(self, _ids):
            return []

    class _FakeConfRepo:
        invalidated = 0

        async def invalidate_active_confirmations(self, _uid: str):
            self.invalidated += 1
            return 1

    cart_repo = _FakeCartRepo()
    conf_repo = _FakeConfRepo()
    svc = GroupService(
        group_repo=_FakeGroupRepo(),  # type: ignore[arg-type]
        cart_repo=cart_repo,  # type: ignore[arg-type]
        cart_service=_FakeCartSvc(),  # type: ignore[arg-type]
        restaurant_repo=_FakeRestRepo(),  # type: ignore[arg-type]
        confirmation_repo=conf_repo,  # type: ignore[arg-type]
    )

    # Shahid trying to edit/delete Nibir's item -> 403 FORBIDDEN
    with pytest.raises(DomainError) as exc_info:
        await svc.update_group_item(
            "TWIG-5555",
            item_uuid,
            PatchGroupItemRequest(participant_name="Shahid", quantity=0),
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "FORBIDDEN"
    assert cart_repo.updated is None

    # Nibir editing Nibir's own item -> succeeds & invalidates confirmations
    await svc.update_group_item(
        "TWIG-5555",
        item_uuid,
        PatchGroupItemRequest(participant_name="Nibir", quantity=2),
    )
    assert cart_repo.updated is not None
    assert cart_repo.updated["quantity"] == 2
    assert cart_repo.updated["mode"] == "set"
    assert conf_repo.invalidated == 1

    # Per-person split sums exactly to subtotal + delivery fee (remainder goes cleanly to host)
    splits = compute_per_person_split(
        items=[
            {"added_by_name": None, "line_total_inr": 200},
            {"added_by_name": "Nibir", "line_total_inr": 260},
            {"added_by_name": "Shahid", "line_total_inr": 140},
        ],
        host_name="Host",
        delivery_fee_inr=35,
    )
    assert sum(s.subtotal_inr for s in splits) == 600
    assert sum(s.delivery_share_inr for s in splits) == 35
    assert sum(s.total_inr for s in splits) == 635
    assert splits[0].name == "Host"


@pytest.mark.asyncio
async def test_same_turn_cart_restaurant_conflict_blocks_clear_other_restaurant() -> None:
    from app.services.cart_service import CartService

    # Step 1: First add_to_cart returns CART_RESTAURANT_CONFLICT
    conflict_payload = json.dumps(
        {
            "code": "CART_RESTAURANT_CONFLICT",
            "message": "Your cart already has items from 'R001'. This cart includes 2 item(s) added by group friend(s) (Nibir).",
            "details": {
                "current_restaurant_id": "R001",
                "requested_restaurant_id": "R002",
                "friend_items_count": 2,
                "friend_names": ["Nibir"],
            },
        }
    )
    mock_session = AsyncMock()
    mock_session.call_tool.return_value = (conflict_payload, True)

    ai_first = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "add_to_cart",
                "args": {"restaurant_id": "R002", "dish_id": "D0100", "quantity": 1},
                "id": "call_1",
            }
        ],
    )
    state_after_first = await mcp_tool_executor(
        {
            "messages": [ai_first],
            "known_safe_dishes": {"R002": ["D0100"]},
            "cart_snapshot": {"is_empty": False, "restaurant_id": "R001", "items": [{"dish_id": "D0001"}]},
            "turn_tool_steps": 0,
            "turn_restaurant_conflict": False,
        },
        {"configurable": {"mcp_session": mock_session}},
    )
    assert state_after_first["turn_restaurant_conflict"] is True
    assert state_after_first["last_tool_messages"][0]["status"] == "blocked"

    # Step 2: Same-turn retry with clear_other_restaurant=True MUST be blocked without calling /mcp
    mock_session.call_tool.reset_mock()
    ai_retry = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "add_to_cart",
                "args": {
                    "restaurant_id": "R002",
                    "dish_id": "D0100",
                    "quantity": 1,
                    "clear_other_restaurant": True,
                },
                "id": "call_2",
            }
        ],
    )
    state_after_retry = await mcp_tool_executor(
        {
            "messages": [ai_retry],
            "known_safe_dishes": {"R002": ["D0100"]},
            "cart_snapshot": {"is_empty": False, "restaurant_id": "R001", "items": [{"dish_id": "D0001"}]},
            "turn_tool_steps": 1,
            "turn_restaurant_conflict": state_after_first["turn_restaurant_conflict"],
        },
        {"configurable": {"mcp_session": mock_session}},
    )
    mock_session.call_tool.assert_not_awaited()
    assert state_after_retry["last_tool_messages"][0]["status"] == "blocked"
    assert "Do NOT clear the existing cart automatically in the same turn" in state_after_retry["last_tool_messages"][0]["error"]

    # Also verify CartService includes friend_items_count & friend_names on CART_RESTAURANT_CONFLICT
    class _FakeConflictCartRepo:
        async def get_cart_and_target(self, **_kw):
            return {
                "cart_id": "cart-1",
                "current_restaurant_id": "R001",
                "current_restaurant_name": "Spice Hub",
                "target_restaurant_id": "R002",
                "target_restaurant_name": "Dosa Point",
                "target_restaurant_is_open": True,
                "target_dish_id": "D0100",
                "target_dish_name": "Masala Dosa",
                "veg_type": "veg",
                "jain_friendly": False,
                "allergens": [],
            }

        async def get_cart_with_items(self, _uid: str):
            return [
                {"item_id": "i1", "quantity": 1, "added_by_name": None},
                {"item_id": "i2", "quantity": 2, "added_by_name": "Nibir"},
            ]

    cart_svc = CartService(_FakeConflictCartRepo(), object())  # type: ignore[arg-type]
    host = UserContext(
        user_id="host-1",
        email="h@example.com",
        name="Host",
        city="Bengaluru",
        lat=12.97,
        lng=77.59,
        diet="veg",
        allergens=[],
    )
    with pytest.raises(DomainError) as exc_info:
        await cart_svc.add_to_cart(host, restaurant_id="R002", dish_id="D0100", quantity=1)
    assert exc_info.value.code == "CART_RESTAURANT_CONFLICT"
    assert exc_info.value.status_code == 409
    assert exc_info.value.details["friend_items_count"] == 2
    assert exc_info.value.details["friend_names"] == ["Nibir"]
    assert "Nibir" in exc_info.value.message


def test_builder_includes_compact_dish_lookup_table_in_working_memory() -> None:
    prompt = build_system_prompt(
        user_profile={"city": "Chennai", "diet": "veg"},
        cart_snapshot={"is_empty": True},
        working_memory={
            "selected_restaurant_id": "R090",
            "last_shown_dishes": [
                {
                    "id": "D2241",
                    "restaurant_id": "R090",
                    "name": "Special Veg Thali",
                    "price": 228,
                    "spice_level": 2,
                    "jain_friendly": True,
                },
                {
                    "id": "D2242",
                    "name": "Mini Veg Thali",
                    "price": 180,
                    "spice_level": 1,
                    "jain_friendly": False,
                },
            ],
        },
    )
    assert "dish_id | restaurant_id | name | ₹price | spice | jain" in prompt
    assert "D2241 | R090 | Special Veg Thali | ₹228 | 2 | yes" in prompt
    assert "D2242 | R090 | Mini Veg Thali | ₹180 | 1 | no" in prompt
    assert "special veg thali cheapest" in AGENT_POLICIES


