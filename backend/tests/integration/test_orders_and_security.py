"""Integration tests for auth cache invalidation, checkout locks, high-value gate, and cancel rules."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest


async def _find_open_dish(db_pool: Any, city: str = "Bengaluru") -> dict[str, Any]:
    async with db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT d.id AS dish_id, d.restaurant_id, d.price, d.veg_type, d.allergens
                FROM dishes d
                JOIN restaurants r ON r.id = d.restaurant_id
                WHERE r.is_open = TRUE AND LOWER(r.city) = LOWER(%s)
                  AND d.veg_type = 'veg' AND cardinality(d.allergens) = 0
                  AND d.price > 0
                ORDER BY d.price DESC
                LIMIT 1
                """,
                (city,),
            )
            row = await cur.fetchone()
            assert row is not None, f"Seeded open veg dish not found in {city}"
            return row


async def _find_closed_restaurant_dish(db_pool: Any) -> dict[str, Any]:
    async with db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT d.id AS dish_id, d.restaurant_id
                FROM dishes d
                JOIN restaurants r ON r.id = d.restaurant_id
                WHERE r.is_open = FALSE
                LIMIT 1
                """
            )
            row = await cur.fetchone()
            assert row is not None, "Seeded closed restaurant dish not found"
            return row


@pytest.mark.asyncio(loop_scope="module")
async def test_patch_profile_invalidates_token_cache_immediately(
    api_client: httpx.AsyncClient, db_pool: Any, eval_user_factory: Any
) -> None:
    user = await eval_user_factory(diet="nonveg", allergens=[])
    headers = {"Authorization": f"Bearer {user['token']}"}

    # Prime the 30s token cache
    me1 = await api_client.get("/api/auth/me", headers=headers)
    assert me1.status_code == 200
    assert me1.json()["diet"] == "nonveg"

    # Patch diet to veg + peanut allergen (normalizing plural)
    patched = await api_client.patch(
        "/api/users/me",
        headers=headers,
        json={"diet": "veg", "allergens": ["peanuts"]},
    )
    assert patched.status_code == 200
    assert patched.json()["diet"] == "veg"
    assert patched.json()["allergens"] == ["peanut"]

    # Immediate re-read MUST reflect new diet/allergens (cache invalidated)
    me2 = await api_client.get("/api/auth/me", headers=headers)
    assert me2.status_code == 200
    assert me2.json()["diet"] == "veg"
    assert me2.json()["allergens"] == ["peanut"]


@pytest.mark.asyncio(loop_scope="module")
async def test_closed_restaurant_is_blocked(
    api_client: httpx.AsyncClient, db_pool: Any, eval_user_factory: Any
) -> None:
    user = await eval_user_factory()
    closed = await _find_closed_restaurant_dish(db_pool)
    resp = await api_client.post(
        "/api/cart/items",
        headers={"Authorization": f"Bearer {user['token']}"},
        json={
            "restaurant_id": closed["restaurant_id"],
            "dish_id": closed["dish_id"],
            "quantity": 1,
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "RESTAURANT_CLOSED"


@pytest.mark.asyncio(loop_scope="module")
async def test_expired_and_stale_confirmations_rejected(
    api_client: httpx.AsyncClient, db_pool: Any, eval_user_factory: Any
) -> None:
    user = await eval_user_factory()
    headers = {"Authorization": f"Bearer {user['token']}"}
    dish = await _find_open_dish(db_pool)

    await api_client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": dish["restaurant_id"], "dish_id": dish["dish_id"], "quantity": 1},
    )
    preview = (await api_client.post("/api/orders/preview", headers=headers, json={})).json()
    conf_id = preview["confirmation_id"]
    assert conf_id.startswith("conf_")

    # Mutating cart invalidates active confirmation
    await api_client.post(
        "/api/cart/items",
        headers=headers,
        json={
            "restaurant_id": dish["restaurant_id"],
            "dish_id": dish["dish_id"],
            "quantity": 2,
            "mode": "set",
        },
    )
    stale_resp = await api_client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": conf_id},
    )
    assert stale_resp.status_code == 409
    assert stale_resp.json()["error"]["code"] in ("CONFIRMATION_EXPIRED", "CONFIRMATION_STALE_CART")

    # Fresh preview manually expired in DB -> CONFIRMATION_EXPIRED
    preview2 = (await api_client.post("/api/orders/preview", headers=headers, json={})).json()
    async with db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE order_confirmations SET expires_at = NOW() - INTERVAL '1 minute' WHERE id = %s",
                (preview2["confirmation_id"],),
            )
    expired_resp = await api_client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview2["confirmation_id"]},
    )
    assert expired_resp.status_code == 409
    assert expired_resp.json()["error"]["code"] == "CONFIRMATION_EXPIRED"


@pytest.mark.asyncio(loop_scope="module")
async def test_high_value_gate_over_2000(
    api_client: httpx.AsyncClient, db_pool: Any, eval_user_factory: Any
) -> None:
    user = await eval_user_factory(budget=10000)
    headers = {"Authorization": f"Bearer {user['token']}"}
    dish = await _find_open_dish(db_pool)
    qty = max(1, (2200 // int(dish["price"])) + 1)

    await api_client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": dish["restaurant_id"], "dish_id": dish["dish_id"], "quantity": qty},
    )
    preview = (await api_client.post("/api/orders/preview", headers=headers, json={})).json()
    assert preview["total_inr"] > 2000
    assert preview["requires_high_value_reconfirm"] is True

    blocked = await api_client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"], "confirm_high_value": False},
    )
    assert blocked.status_code == 422
    assert blocked.json()["error"]["code"] == "HIGH_VALUE_RECONFIRM_REQUIRED"

    ok = await api_client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"], "confirm_high_value": True},
    )
    assert ok.status_code == 201
    assert ok.json()["status"] == "PLACED"


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_double_place_order_only_one_succeeds(
    api_client: httpx.AsyncClient, db_pool: Any, eval_user_factory: Any
) -> None:
    user = await eval_user_factory(budget=10000)
    headers = {"Authorization": f"Bearer {user['token']}"}
    dish = await _find_open_dish(db_pool)

    await api_client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": dish["restaurant_id"], "dish_id": dish["dish_id"], "quantity": 1},
    )
    preview = (await api_client.post("/api/orders/preview", headers=headers, json={})).json()
    payload = {"confirmation_id": preview["confirmation_id"], "confirm_high_value": True}

    r1, r2 = await asyncio.gather(
        api_client.post("/api/orders", headers=headers, json=payload),
        api_client.post("/api/orders", headers=headers, json=payload),
    )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [201, 409]
    loser = r1 if r1.status_code == 409 else r2
    assert loser.json()["error"]["code"] == "CONFIRMATION_ALREADY_USED"


@pytest.mark.asyncio(loop_scope="module")
async def test_cancel_order_blocked_after_preparing_and_user_isolation(
    api_client: httpx.AsyncClient, db_pool: Any, eval_user_factory: Any
) -> None:
    user_a = await eval_user_factory(budget=10000)
    user_b = await eval_user_factory(budget=10000)
    headers_a = {"Authorization": f"Bearer {user_a['token']}"}
    headers_b = {"Authorization": f"Bearer {user_b['token']}"}
    dish = await _find_open_dish(db_pool)

    # Order 1: cancel while PLACED succeeds
    await api_client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"restaurant_id": dish["restaurant_id"], "dish_id": dish["dish_id"], "quantity": 1},
    )
    p1 = (await api_client.post("/api/orders/preview", headers=headers_a, json={})).json()

    # Cross-user confirmation hijack rejected
    hijack = await api_client.post(
        "/api/orders",
        headers=headers_b,
        json={"confirmation_id": p1["confirmation_id"]},
    )
    assert hijack.status_code == 403

    o1 = (await api_client.post("/api/orders", headers=headers_a, json={"confirmation_id": p1["confirmation_id"]})).json()
    # Cross-user tracking rejected
    assert (await api_client.get(f"/api/orders/{o1['order_id']}", headers=headers_b)).status_code == 404

    cancel_ok = await api_client.post(
        f"/api/orders/{o1['order_id']}/cancel",
        headers=headers_a,
        json={"reason": "Changed my mind"},
    )
    assert cancel_ok.status_code == 200
    assert cancel_ok.json()["status"] == "CANCELLED"

    # Order 2: move to PREPARING -> cancel must return 409 ORDER_NOT_CANCELLABLE
    await api_client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"restaurant_id": dish["restaurant_id"], "dish_id": dish["dish_id"], "quantity": 1},
    )
    p2 = (await api_client.post("/api/orders/preview", headers=headers_a, json={})).json()
    o2 = (await api_client.post("/api/orders", headers=headers_a, json={"confirmation_id": p2["confirmation_id"]})).json()
    async with db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("UPDATE orders SET status = 'PREPARING' WHERE id = %s", (o2["order_id"],))

    cancel_blocked = await api_client.post(
        f"/api/orders/{o2['order_id']}/cancel",
        headers=headers_a,
        json={},
    )
    assert cancel_blocked.status_code == 409
    assert cancel_blocked.json()["error"]["code"] == "ORDER_NOT_CANCELLABLE"
