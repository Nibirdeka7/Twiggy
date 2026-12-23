"""Raw parameterized SQL repository for carts and cart_items (minimal round-trips)."""

from __future__ import annotations

from typing import Any

from psycopg_pool import AsyncConnectionPool


class CartRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def ensure_cart(self, user_id: str) -> str:
        """Return the user's cart_id in 1 round-trip on the hot path."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT id FROM carts WHERE user_id = %s",
                    (user_id,),
                )
                row = await cur.fetchone()
                if row:
                    return str(row["id"])
                await cur.execute(
                    """
                    INSERT INTO carts (user_id)
                    VALUES (%s)
                    ON CONFLICT (user_id) DO UPDATE SET updated_at = carts.updated_at
                    RETURNING id
                    """,
                    (user_id,),
                )
                return str((await cur.fetchone())["id"])

    async def get_cart_with_items(self, user_id: str) -> list[dict[str, Any]]:
        """Fetch cart metadata, restaurant, and all items in 1 single SQL query."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT c.id AS cart_id, c.user_id, c.restaurant_id,
                           r.name AS restaurant_name, r.lat AS restaurant_lat,
                           r.lng AS restaurant_lng, r.is_open AS restaurant_is_open,
                           ci.id AS item_id, ci.dish_id, ci.quantity, ci.added_by_name,
                           d.name AS dish_name, d.veg_type, d.jain_friendly,
                           d.spice_level, d.allergens, d.price AS unit_price_inr,
                           d.prep_minutes
                    FROM carts c
                    LEFT JOIN restaurants r ON r.id = c.restaurant_id
                    LEFT JOIN cart_items ci ON ci.cart_id = c.id
                    LEFT JOIN dishes d ON d.id = ci.dish_id
                    WHERE c.user_id = %s
                    ORDER BY d.name ASC, d.id ASC
                    """,
                    (user_id,),
                )
                return await cur.fetchall()

    async def get_cart_and_target(
        self,
        *,
        user_id: str,
        restaurant_id: str,
        dish_id: str,
    ) -> dict[str, Any]:
        """Fetch user cart + current restaurant + target restaurant + target dish in 1 query."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT c.id AS cart_id,
                           c.restaurant_id AS current_restaurant_id,
                           cr.name AS current_restaurant_name,
                           r.id AS target_restaurant_id,
                           r.name AS target_restaurant_name,
                           r.is_open AS target_restaurant_is_open,
                           d.id AS target_dish_id,
                           d.restaurant_id AS target_dish_restaurant_id,
                           d.name AS target_dish_name,
                           d.veg_type,
                           d.jain_friendly,
                           d.allergens,
                           d.spice_level,
                           d.price,
                           d.prep_minutes
                    FROM (SELECT 1) AS anchor
                    LEFT JOIN carts c ON c.user_id = %s
                    LEFT JOIN restaurants cr ON cr.id = c.restaurant_id
                    LEFT JOIN restaurants r ON r.id = %s
                    LEFT JOIN dishes d ON d.id = %s AND d.restaurant_id = %s
                    """,
                    (user_id, restaurant_id, dish_id, restaurant_id),
                )
                return await cur.fetchone()

    async def upsert_item_atomic(
        self,
        *,
        cart_id: str,
        restaurant_id: str,
        dish_id: str,
        quantity: int,
        mode: str,
        clear_other_restaurant: bool = False,
        added_by_name: str | None = None,
    ) -> None:
        """Mutate cart_items and update carts.restaurant_id in 1 round-trip on the common path."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                if mode == "set" and quantity == 0:
                    await cur.execute(
                        """
                        WITH mutated AS (
                            DELETE FROM cart_items
                            WHERE cart_id = %s AND dish_id = %s
                            RETURNING id
                        ),
                        remaining AS (
                            SELECT COUNT(*)::int AS cnt
                            FROM cart_items
                            WHERE cart_id = %s
                              AND id NOT IN (SELECT id FROM mutated)
                        )
                        UPDATE carts
                        SET restaurant_id = CASE
                                WHEN (SELECT cnt FROM remaining) > 0 THEN restaurant_id
                                ELSE NULL
                            END,
                            updated_at = NOW()
                        WHERE id = %s
                        """,
                        (cart_id, dish_id, cart_id, cart_id),
                    )
                    return

                if clear_other_restaurant:
                    async with conn.transaction():
                        await cur.execute(
                            "DELETE FROM cart_items WHERE cart_id = %s",
                            (cart_id,),
                        )
                        await cur.execute(
                            """
                            INSERT INTO cart_items (cart_id, dish_id, quantity, added_by_name)
                            VALUES (%s, %s, %s, %s)
                            """,
                            (cart_id, dish_id, min(50, quantity), added_by_name),
                        )
                        await cur.execute(
                            "UPDATE carts SET restaurant_id = %s, updated_at = NOW() WHERE id = %s",
                            (restaurant_id, cart_id),
                        )
                    return

                if mode == "set":
                    await cur.execute(
                        """
                        WITH upserted AS (
                            INSERT INTO cart_items (cart_id, dish_id, quantity, added_by_name)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (cart_id, dish_id)
                            DO UPDATE SET
                                quantity = LEAST(50, EXCLUDED.quantity),
                                added_by_name = COALESCE(EXCLUDED.added_by_name, cart_items.added_by_name)
                            RETURNING id
                        )
                        UPDATE carts
                        SET restaurant_id = %s, updated_at = NOW()
                        WHERE id = %s
                        """,
                        (cart_id, dish_id, quantity, added_by_name, restaurant_id, cart_id),
                    )
                else:
                    await cur.execute(
                        """
                        WITH upserted AS (
                            INSERT INTO cart_items (cart_id, dish_id, quantity, added_by_name)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (cart_id, dish_id)
                            DO UPDATE SET
                                quantity = LEAST(50, cart_items.quantity + EXCLUDED.quantity),
                                added_by_name = COALESCE(EXCLUDED.added_by_name, cart_items.added_by_name)
                            RETURNING id
                        )
                        UPDATE carts
                        SET restaurant_id = %s, updated_at = NOW()
                        WHERE id = %s
                        """,
                        (cart_id, dish_id, quantity, added_by_name, restaurant_id, cart_id),
                    )

    async def get_item_for_user(self, *, item_id: str, user_id: str) -> dict[str, Any] | None:
        """Fetch a cart_item scoped strictly to user_id."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT ci.id AS item_id, ci.cart_id, ci.dish_id, ci.quantity,
                           ci.added_by_name, c.restaurant_id
                    FROM cart_items ci
                    JOIN carts c ON c.id = ci.cart_id
                    WHERE ci.id = %s AND c.user_id = %s
                    """,
                    (item_id, user_id),
                )
                return await cur.fetchone()
