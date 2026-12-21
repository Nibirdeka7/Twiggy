"""Raw parameterized SQL repository for carts and cart_items (strict user_id scoping)."""

from __future__ import annotations

from typing import Any

from psycopg_pool import AsyncConnectionPool


class CartRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get_or_create_cart(self, user_id: str) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO carts (user_id)
                    VALUES (%s)
                    ON CONFLICT (user_id) DO NOTHING
                    """,
                    (user_id,),
                )
                await cur.execute(
                    """
                    SELECT c.id, c.user_id, c.restaurant_id, c.updated_at,
                           r.name AS restaurant_name, r.lat AS restaurant_lat,
                           r.lng AS restaurant_lng, r.is_open AS restaurant_is_open
                    FROM carts c
                    LEFT JOIN restaurants r ON r.id = c.restaurant_id
                    WHERE c.user_id = %s
                    """,
                    (user_id,),
                )
                return await cur.fetchone()

    async def get_cart_items(self, cart_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT ci.id AS item_id, ci.dish_id, ci.quantity,
                           d.name AS dish_name, d.veg_type, d.jain_friendly,
                           d.spice_level, d.allergens, d.price AS unit_price_inr,
                           d.prep_minutes
                    FROM cart_items ci
                    JOIN dishes d ON d.id = ci.dish_id
                    WHERE ci.cart_id = %s
                    ORDER BY d.name ASC, d.id ASC
                    """,
                    (cart_id,),
                )
                return await cur.fetchall()

    async def clear_cart_and_set_restaurant(self, cart_id: str, restaurant_id: str | None) -> None:
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("DELETE FROM cart_items WHERE cart_id = %s", (cart_id,))
                    await cur.execute(
                        "UPDATE carts SET restaurant_id = %s, updated_at = NOW() WHERE id = %s",
                        (restaurant_id, cart_id),
                    )

    async def upsert_item(
        self,
        *,
        cart_id: str,
        restaurant_id: str,
        dish_id: str,
        quantity: int,
        mode: str,
    ) -> None:
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    if mode == "set" and quantity == 0:
                        await cur.execute(
                            "DELETE FROM cart_items WHERE cart_id = %s AND dish_id = %s",
                            (cart_id, dish_id),
                        )
                    elif mode == "set":
                        await cur.execute(
                            """
                            INSERT INTO cart_items (cart_id, dish_id, quantity)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (cart_id, dish_id)
                            DO UPDATE SET quantity = LEAST(50, EXCLUDED.quantity)
                            """,
                            (cart_id, dish_id, quantity),
                        )
                    else:
                        await cur.execute(
                            """
                            INSERT INTO cart_items (cart_id, dish_id, quantity)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (cart_id, dish_id)
                            DO UPDATE SET quantity = LEAST(50, cart_items.quantity + EXCLUDED.quantity)
                            """,
                            (cart_id, dish_id, quantity),
                        )

                    await cur.execute(
                        "SELECT COUNT(*) AS cnt FROM cart_items WHERE cart_id = %s",
                        (cart_id,),
                    )
                    cnt = int((await cur.fetchone())["cnt"])
                    next_rest_id = restaurant_id if cnt > 0 else None
                    await cur.execute(
                        "UPDATE carts SET restaurant_id = %s, updated_at = NOW() WHERE id = %s",
                        (next_rest_id, cart_id),
                    )
