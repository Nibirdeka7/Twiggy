"""Regression tests for v0.6.3 dish search grounding, single-step high-value confirm, and prompt schema parity."""

from __future__ import annotations

import ast
import inspect
import json
import re
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.nodes.confirmation_gate import confirmation_gate
from app.agent.nodes.load_context import load_context
from app.agent.nodes.routing import MAX_TOOL_STEPS, route_after_reason
from app.agent.prompts.examples import FEW_SHOT_EXAMPLES
from app.core.exceptions import DomainError
from app.mcp import server as mcp_server
from app.repositories import restaurant_repo as rest_repo_mod
from app.repositories.restaurant_repo import (
    RestaurantRepository,
    _CatalogSnapshot,
    clear_catalog_cache,
    is_restaurant_name_match,
)
from app.schemas.auth import UserContext
from app.services.order_service import OrderService
from app.services.restaurant_service import RestaurantService

REPO_ROOT = Path(__file__).resolve().parents[3]


class _DatasetRestRepo:
    """In-memory adapter over the real seeded dataset JSONs for deterministic tests."""

    def __init__(self) -> None:
        self._restaurants = json.loads(
            (REPO_ROOT / "data" / "restaurants.json").read_text(encoding="utf-8")
        )
        self._dishes = json.loads(
            (REPO_ROOT / "data" / "dishes.json").read_text(encoding="utf-8")
        )
        self._dishes_by_rest: dict[str, list[dict[str, Any]]] = {}
        for d in self._dishes:
            self._dishes_by_rest.setdefault(d["restaurant_id"], []).append(d)

    async def search_open_restaurants(
        self,
        *,
        city: str,
        query: str | None = None,
        cuisine: str | None = None,
        min_rating: float | None = None,
    ) -> list[dict[str, Any]]:
        c_low = city.lower()
        q_low = query.lower() if query else None
        out = []
        for r in self._restaurants:
            if not r["is_open"] or r["city"].lower() != c_low:
                continue
            if cuisine and cuisine.lower() not in r["cuisine"].lower():
                continue
            if min_rating is not None and float(r["rating"]) < min_rating:
                continue
            if q_low:
                if (
                    q_low not in r["name"].lower()
                    and q_low not in r["cuisine"].lower()
                    and not any(
                        q_low in d["name"].lower() for d in self._dishes_by_rest.get(r["id"], [])
                    )
                ):
                    continue
            out.append(r)
        return out

    async def get_dishes_for_restaurants(self, restaurant_ids: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rid in restaurant_ids:
            out.extend(self._dishes_by_rest.get(rid, []))
        return out

    async def get_restaurant(self, restaurant_id: str) -> dict[str, Any] | None:
        return next((r for r in self._restaurants if r["id"] == restaurant_id), None)

    async def get_menu_dishes(
        self,
        *,
        restaurant_id: str,
        max_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        search_term: str | None = None,
    ) -> list[dict[str, Any]]:
        s_low = search_term.lower() if search_term else None
        out = []
        for d in self._dishes_by_rest.get(restaurant_id, []):
            if max_price is not None and int(d["price"]) > max_price:
                continue
            if min_spice is not None and int(d["spice_level"]) < min_spice:
                continue
            if max_spice is not None and int(d["spice_level"]) > max_spice:
                continue
            if s_low and s_low not in d["name"].lower():
                continue
            out.append(d)
        return out

    async def get_open_cuisines_in_city(self, city: str) -> list[str]:
        return sorted(
            {
                r["cuisine"]
                for r in self._restaurants
                if r["is_open"] and r["city"].lower() == city.lower()
            }
        )


def _delhi_nonveg_user() -> UserContext:
    return UserContext(
        user_id="u-delhi",
        email="delhi@example.com",
        name="Delhi User",
        city="Delhi",
        lat=28.62248,
        lng=77.21457,
        diet="nonveg",
        allergens=[],
        default_budget=500,
    )


@pytest.mark.asyncio
async def test_delhi_biriyani_does_not_return_synthetic_biryani_express_93() -> None:
    svc = RestaurantService(_DatasetRestRepo())  # type: ignore[arg-type]
    for q in ("biryani", "biriyani", "briyani"):
        res = await svc.search_restaurants(_delhi_nonveg_user(), query=q, cuisine=None)
        assert res.count == 0
        assert res.restaurants == []
        assert all(r.id != "R093" for r in res.restaurants)
        assert res.unavailable_reason is not None
        assert "Street Food" in res.available_cuisines_in_city
        assert "North Indian" in res.available_cuisines_in_city

    # Verify RestaurantRepository itself also enforces the deterministic restaurant-name lookup rule
    restaurants = json.loads((REPO_ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((REPO_ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    by_rest: dict[str, list[dict[str, Any]]] = {}
    for d in dishes:
        by_rest.setdefault(d["restaurant_id"], []).append(d)

    # Include synthetic Spice House 7 alongside real dataset rows to verify exact digit-name lookup
    synthetic_r = {
        "id": "R999",
        "name": "Spice House 7",
        "city": "Delhi",
        "cuisine": "North Indian",
        "description": "Test.",
        "lat": 28.62,
        "lng": 77.21,
        "rating": 4.5,
        "open_hours": "10:00-23:00",
        "is_open": True,
        "price_band": 2,
    }
    synthetic_d = {
        "id": "D9999",
        "restaurant_id": "R999",
        "name": "Dal Tadka",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 2,
        "allergens": [],
        "price": 220,
        "prep_minutes": 12,
        "rating": 4.4,
    }
    all_r = [*restaurants, synthetic_r]
    by_rest["R999"] = [synthetic_d]
    prev_cache = rest_repo_mod._catalog_cache
    rest_repo_mod._catalog_cache = _CatalogSnapshot(
        restaurants_list=all_r,
        restaurants_by_id={r["id"]: r for r in all_r},
        dishes_by_restaurant=by_rest,
        dishes_by_id={d["id"]: d for d in [*dishes, synthetic_d]},
    )
    try:
        repo = RestaurantRepository(None)  # type: ignore[arg-type]
        repo_svc = RestaurantService(repo)

        # Single-word dish query must NOT match Biryani Express 93 in repo or service
        assert await repo.search_open_restaurants(city="Delhi", query="biryani") == []
        res_repo = await repo_svc.search_restaurants(_delhi_nonveg_user(), query="biryani")
        assert res_repo.count == 0

        # Digit-containing restaurant lookup "Spice House 7" matches R999 (and not unrelated rows)
        res_named = await repo_svc.search_restaurants(_delhi_nonveg_user(), query="Spice House 7")
        assert [r.id for r in res_named.restaurants] == ["R999"]
        assert res_named.restaurants[0].sample_dishes[0]["id"] == "D9999"

        # Exact dataset ID lookup "R007" matches Dosa Junction 7 in Bengaluru
        blr_user = UserContext(
            user_id="u-blr",
            email="blr@example.com",
            name="BLR User",
            city="Bengaluru",
            lat=12.97,
            lng=77.59,
            diet="veg",
            allergens=[],
            default_budget=500,
        )
        res_r007 = await repo_svc.search_restaurants(blr_user, query="R007")
        assert [r.id for r in res_r007.restaurants] == ["R007"]

        # Two-word name lookup "Spice House" matches real Spice House 64 & 94 in Hyderabad
        hyd_user = UserContext(
            user_id="u-hyd",
            email="hyd@example.com",
            name="HYD User",
            city="Hyderabad",
            lat=17.38,
            lng=78.48,
            diet="nonveg",
            allergens=[],
            default_budget=500,
        )
        res_hyd = await repo_svc.search_restaurants(hyd_user, query="Spice House")
        assert {r.id for r in res_hyd.restaurants} == {"R064", "R094"}

        # Helper unit checks
        assert is_restaurant_name_match("Spice House 7", "R007", "Spice House 7") is True
        assert is_restaurant_name_match("R007", "R007", "Dosa Junction 7") is True
        assert is_restaurant_name_match("biryani", "R093", "Biryani Express 93") is False
        assert is_restaurant_name_match("butter chicken", "R050", "Butter Express 50") is False
        assert is_restaurant_name_match("Biryani Express", "R093", "Biryani Express 93") is True
    finally:
        rest_repo_mod._catalog_cache = prev_cache
        if prev_cache is None:
            clear_catalog_cache()


@pytest.mark.asyncio
async def test_delhi_chole_bhature_returns_only_restaurants_with_matching_dishes() -> None:
    svc = RestaurantService(_DatasetRestRepo())  # type: ignore[arg-type]
    res = await svc.search_restaurants(_delhi_nonveg_user(), query="chole bhature", cuisine=None)

    assert res.count > 0
    assert {r.id for r in res.restaurants} == {"R009", "R033", "R081", "R105"}
    for r in res.restaurants:
        assert r.sample_dishes
        for sd in r.sample_dishes:
            assert "chole bhature" in sd["name"].lower()


@pytest.mark.asyncio
async def test_single_step_combined_high_value_confirm_and_direct_mcp_still_blocked() -> None:
    # 1. Unconfirmed place_order is still blocked in confirmation_gate
    ai_place = AIMessage(
        content="",
        tool_calls=[{"name": "place_order", "args": {"confirmation_id": "conf_hv"}, "id": "tc1"}],
    )
    blocked = await confirmation_gate(
        {
            "messages": [ai_place],
            "active_confirmation_id": "conf_hv",
            "awaiting_confirmation": True,
            "preview_total_inr": 2335,
            "requires_high_value_reconfirm": True,
            "user_confirmed_preview": False,
            "user_confirmed_high_value": False,
            "turn_tool_steps": 0,
        },
        {"configurable": {}},
    )
    assert blocked["gate_blocked"] is True
    assert blocked["turn_tool_steps"] == 1  # Guarantees gate loop terminates at MAX_TOOL_STEPS!

    # Repeated blocks hit MAX_TOOL_STEPS and route cleanly to end
    assert (
        route_after_reason({"messages": [ai_place], "turn_tool_steps": MAX_TOOL_STEPS}) == "end"
    )

    # 2. Single explicit affirmative after ₹5,460 combined >₹2,000 + budget preview warning passes gate
    ctx_updates = await load_context(
        {
            "messages": [HumanMessage(content="Yes, confirm")],
            "active_confirmation_id": "conf_hv",
            "awaiting_confirmation": True,
            "preview_total_inr": 5460,
            "requires_high_value_reconfirm": True,
            "user_confirmed_preview": False,
            "user_confirmed_high_value": False,
        },
        {"configurable": {"thread_id": "conv-hv"}},
    )
    assert ctx_updates["user_confirmed_preview"] is True
    assert ctx_updates["user_confirmed_high_value"] is True
    approved = await confirmation_gate(
        {
            "messages": [ai_place],
            "active_confirmation_id": "conf_hv",
            "awaiting_confirmation": True,
            "preview_total_inr": 5460,
            "requires_high_value_reconfirm": True,
            "cart_snapshot": {"is_empty": False, "items": [{"dish_id": "D001"}]},
            **ctx_updates,
        },
        {"configurable": {}},
    )
    assert approved["gate_blocked"] is False
    assert approved["approved_place_order_args"] == {
        "confirmation_id": "conf_hv",
        "confirm_high_value": True,
    }

    # 2b. Confirmation gate on empty cart returns empty-cart / already-placed message
    empty_blocked = await confirmation_gate(
        {
            "messages": [ai_place],
            "active_confirmation_id": None,
            "awaiting_confirmation": False,
            "cart_snapshot": {"is_empty": True, "items": []},
        },
        {"configurable": {}},
    )
    assert empty_blocked["gate_blocked"] is True
    assert "already been placed" in empty_blocked["messages"][0].content.lower()
    assert "call preview_order first" not in empty_blocked["messages"][0].content.lower()

    # 3. Direct OrderService / MCP place_order without confirm_high_value=True is STILL hard-blocked!
    from app.services.confirmation_service import compute_cart_hash

    class _FakeOrderRepoWithHash:
        async def place_order_tx(self, *, validate_callback, **_kwargs):
            validate_callback(
                {
                    "id": "conf_hv",
                    "restaurant_id": "R001",
                    "cart_hash": compute_cart_hash("R001", []),
                    "total_inr": 2335,
                },
                [],
                {"id": "R001", "name": "Open Kitchen", "is_open": True},
                None,
            )
            raise AssertionError("Should have rejected with HIGH_VALUE_RECONFIRM_REQUIRED")

    order_svc = OrderService(_FakeOrderRepoWithHash())  # type: ignore[arg-type]
    with pytest.raises(DomainError) as exc_info:
        await order_svc.place_order(
            _delhi_nonveg_user(),
            confirmation_id="conf_hv",
            confirm_high_value=False,
        )
    assert exc_info.value.code == "HIGH_VALUE_RECONFIRM_REQUIRED"


def test_few_shot_examples_match_live_mcp_tool_schemas() -> None:
    tool_funcs = {
        "search_restaurants": mcp_server.search_restaurants,
        "get_menu": mcp_server.get_menu,
        "add_to_cart": mcp_server.add_to_cart,
        "view_cart": mcp_server.view_cart,
        "preview_order": mcp_server.preview_order,
        "place_order": mcp_server.place_order,
        "track_order": mcp_server.track_order,
        "cancel_order": mcp_server.cancel_order,
    }
    valid_params = {
        name: set(inspect.signature(fn).parameters.keys())
        for name, fn in tool_funcs.items()
    }

    assert "ILLUSTRATIVE EXAMPLES ONLY" in FEW_SHOT_EXAMPLES
    assert "R_EX" in FEW_SHOT_EXAMPLES

    # Parse every tool invocation pattern `tool_name(...)` from FEW_SHOT_EXAMPLES
    call_pattern = re.compile(r"\b(" + "|".join(tool_funcs.keys()) + r")\(([^)]*)\)")
    matches = list(call_pattern.finditer(FEW_SHOT_EXAMPLES))
    assert len(matches) >= 8

    for m in matches:
        tool_name = m.group(1)
        args_src = m.group(2).strip()
        if not args_src:
            continue
        # Normalize JSON-style booleans/nulls only inside example text for AST parsing
        py_expr = f"f({args_src.replace('true', 'True').replace('false', 'False').replace('null', 'None')})"
        tree = ast.parse(py_expr, mode="eval")
        call_node = tree.body
        assert isinstance(call_node, ast.Call)
        for kw in call_node.keywords:
            assert kw.arg in valid_params[tool_name], (
                f"Example calls {tool_name}({kw.arg}=...) which is NOT in live signature {valid_params[tool_name]}"
            )


@pytest.mark.asyncio
async def test_diet_and_allergen_terms_sanitized_from_cuisine_and_diet() -> None:
    svc = RestaurantService(_DatasetRestRepo())  # type: ignore[arg-type]

    blr_veg = UserContext(
        user_id="u-blr-v",
        email="blrv@example.com",
        name="BLR Veg",
        city="Bengaluru",
        lat=12.97,
        lng=77.59,
        diet="veg",
        allergens=[],
        default_budget=500,
    )
    res_veg = await svc.search_restaurants(blr_veg, cuisine="Vegetarian", max_price=350)
    assert res_veg.count > 0
    assert res_veg.unavailable_reason is None

    delhi_jain = UserContext(
        user_id="u-del-j",
        email="delj@example.com",
        name="Delhi Jain",
        city="Delhi",
        lat=28.62,
        lng=77.21,
        diet="jain",
        allergens=["gluten"],
        default_budget=500,
    )
    res_jain = await svc.search_restaurants(delhi_jain, cuisine="Jain", diet="gluten-free")
    assert res_jain.count > 0
    assert res_jain.unavailable_reason is None
    assert res_jain.applied_guardrails["diet"] == "jain"

    # INT-02: Mumbai light Jain lunch with cuisine="Jain"
    mumbai_jain = UserContext(
        user_id="u-mum-j",
        email="mumj@example.com",
        name="Mumbai Jain",
        city="Mumbai",
        lat=19.07,
        lng=72.87,
        diet="jain",
        allergens=[],
        default_budget=500,
    )
    res_mum = await svc.search_restaurants(mumbai_jain, cuisine="Jain")
    assert res_mum.count > 0
    assert res_mum.unavailable_reason is None
    assert res_mum.applied_guardrails["diet"] == "jain"


@pytest.mark.asyncio
async def test_get_menu_token_fallback_and_int06_name_phrasing_and_hyd_chinese_soy() -> None:
    svc = RestaurantService(_DatasetRestRepo())  # type: ignore[arg-type]

    # R017 (Pune, North Indian) has paneer dishes but no exact "paneer biryani"
    pune_veg = UserContext(
        user_id="u-pune-v",
        email="punev@example.com",
        name="Pune Veg",
        city="Pune",
        lat=18.52,
        lng=73.89,
        diet="veg",
        allergens=[],
        default_budget=400,
    )
    menu = await svc.get_menu(pune_veg, restaurant_id="R017", query="paneer biryani")
    assert len(menu.safe_dishes) > 0
    assert all("paneer" in d.name.lower() for d in menu.safe_dishes)
    assert menu.fallback_note is not None and "paneer" in menu.fallback_note.lower()

    # INT-06 phrasing: missing specific restaurant name uses "No open restaurant matching ..."
    blr_user = UserContext(
        user_id="u-blr",
        email="blr@example.com",
        name="BLR User",
        city="Bengaluru",
        lat=12.97,
        lng=77.59,
        diet="veg",
        allergens=[],
        default_budget=500,
    )
    res_missing_rest = await svc.search_restaurants(blr_user, query="Spice House 7")
    assert res_missing_rest.count == 0
    assert res_missing_rest.unavailable_reason is not None
    assert "No open restaurant matching 'Spice House 7' was found in Bengaluru" in res_missing_rest.unavailable_reason
    assert "serves 'Spice House 7' on its menu" not in res_missing_rest.unavailable_reason

    # Ground truth: Hyderabad has 0 open Chinese restaurants -> unavailable_reason (NOT blocked_reason)
    # with explicit soy-free safe-alternatives guidance.
    hyd_soy = UserContext(
        user_id="u-hyd-s",
        email="hyds@example.com",
        name="HYD Soy",
        city="Hyderabad",
        lat=17.38,
        lng=78.48,
        diet="veg",
        allergens=["soy"],
        default_budget=500,
    )
    res_hyd = await svc.search_restaurants(hyd_soy, cuisine="Chinese")
    assert res_hyd.count == 0
    assert res_hyd.blocked_reason is None
    assert res_hyd.unavailable_reason is not None
    assert "no open Chinese restaurants in Hyderabad" in res_hyd.unavailable_reason
    assert "soy-free" in res_hyd.unavailable_reason
    assert res_hyd.hint is not None and "search_restaurants(cuisine=None, query=None)" in res_hyd.hint

    # When open Chinese restaurants DO exist and all dishes contain soy -> blocked_by_allergens=["soy"]
    class _SoyBlockedRepo:
        _r = [
            {
                "id": "R_CN",
                "name": "Wok Kitchen",
                "city": "TestCity",
                "cuisine": "Chinese",
                "description": "Fresh.",
                "lat": 17.38,
                "lng": 78.48,
                "rating": 4.2,
                "open_hours": "10:00-23:00",
                "is_open": True,
                "price_band": 2,
            }
        ]
        _d = [
            {
                "id": "D_CN1",
                "restaurant_id": "R_CN",
                "name": "Veg Hakka Noodles",
                "veg_type": "veg",
                "jain_friendly": False,
                "spice_level": 2,
                "allergens": ["soy"],
                "price": 220,
                "prep_minutes": 12,
                "rating": 4.3,
            }
        ]

        async def search_open_restaurants(self, *, city: str, cuisine=None, **_kw):
            return [
                r
                for r in self._r
                if r["city"] == city and (not cuisine or cuisine.lower() == r["cuisine"].lower())
            ]

        async def get_dishes_for_restaurants(self, _ids):
            return list(self._d)

        async def get_open_cuisines_in_city(self, _city: str):
            return ["Chinese"]

    soy_user = UserContext(
        user_id="u-soy",
        email="soy@example.com",
        name="Soy User",
        city="TestCity",
        lat=17.38,
        lng=78.48,
        diet="veg",
        allergens=["soy"],
        default_budget=500,
    )
    res_soy_blocked = await RestaurantService(_SoyBlockedRepo()).search_restaurants(  # type: ignore[arg-type]
        soy_user, cuisine="Chinese"
    )
    assert res_soy_blocked.count == 0
    assert res_soy_blocked.unavailable_reason is None
    assert res_soy_blocked.blocked_by_allergens == ["soy"]
    assert res_soy_blocked.blocked_reason is not None

    from app.agent.prompts.policies import AGENT_POLICIES

    assert "NEVER invent a restaurant_id (like R_SPICE_HOUSE_7)" in AGENT_POLICIES
    assert "get_menu(restaurant_id='R041')" in AGENT_POLICIES
    assert "get_menu(restaurant_id='R023')" in AGENT_POLICIES


@pytest.mark.asyncio
async def test_query_allergen_and_diet_conflicts_block_before_token_fallback() -> None:
    svc = RestaurantService(_DatasetRestRepo())  # type: ignore[arg-type]

    # INT-40: "egg fried rice" with egg allergy must NOT fall back to "rice" -> Lemon Rice
    hyd_egg = UserContext(
        user_id="u-hyd-egg",
        email="hydegg@example.com",
        name="HYD Egg",
        city="Hyderabad",
        lat=17.38,
        lng=78.48,
        diet="nonveg",
        allergens=["egg"],
        default_budget=500,
    )
    res_egg = await svc.search_restaurants(hyd_egg, query="egg fried rice")
    assert res_egg.count == 0
    assert res_egg.restaurants == []
    assert "egg" in res_egg.blocked_by_allergens
    assert res_egg.blocked_reason is not None and "egg" in res_egg.blocked_reason.lower()
    assert res_egg.fallback_note is None

    # "chicken biryani" for a veg user must return blocked_reason, NOT fall back to Veg Dum Biryani
    mum_veg = UserContext(
        user_id="u-mum-veg",
        email="mumveg@example.com",
        name="MUM Veg",
        city="Mumbai",
        lat=19.07,
        lng=72.87,
        diet="veg",
        allergens=[],
        default_budget=500,
    )
    res_chk = await svc.search_restaurants(mum_veg, query="chicken biryani")
    assert res_chk.count == 0
    assert res_chk.restaurants == []
    assert "veg" in res_chk.blocked_by_diet
    assert res_chk.blocked_reason is not None and "veg" in res_chk.blocked_reason.lower()
    assert res_chk.fallback_note is None

    # Verify compact examples.py has no fictional restaurant names and stays tiny
    assert "Example Spice Hub" not in FEW_SHOT_EXAMPLES
    assert len(FEW_SHOT_EXAMPLES) < 1200
