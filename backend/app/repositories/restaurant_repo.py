"""Raw parameterized SQL repository for restaurants and dishes."""

from __future__ import annotations

from typing import Any

from psycopg_pool import AsyncConnectionPool


class RestaurantRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def search_open_restaurants(
        self,
        *,
        city: str,
        query: str | None = None,
        cuisine: str | None = None,
        min_rating: float | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["LOWER(city) = LOWER(%s)", "is_open = TRUE"]
        params: list[Any] = [city]

        if cuisine:
            clauses.append("LOWER(cuisine) LIKE LOWER(%s)")
            params.append(f"%{cuisine.strip()}%")

        if min_rating is not None:
            clauses.append("rating >= %s")
            params.append(min_rating)

        if query:
            pattern = f"%{query.strip()}%"
            clauses.append(
                """
                (
                    LOWER(name) LIKE LOWER(%s)
                    OR LOWER(cuisine) LIKE LOWER(%s)
                    OR EXISTS (
                        SELECT 1 FROM dishes d
                        WHERE d.restaurant_id = restaurants.id
                          AND LOWER(d.name) LIKE LOWER(%s)
                    )
                )
                """
            )
            params.extend([pattern, pattern, pattern])

        where_sql = " AND ".join(clauses)
        sql = f"""
            SELECT id, name, city, cuisine, description, lat, lng,
                   rating, open_hours, is_open, price_band
            FROM restaurants
            WHERE {where_sql}
            ORDER BY rating DESC, id ASC
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, tuple(params))
                return await cur.fetchall()

    async def get_restaurant(self, restaurant_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, name, city, cuisine, description, lat, lng,
                           rating, open_hours, is_open, price_band
                    FROM restaurants
                    WHERE id = %s
                    """,
                    (restaurant_id,),
                )
                return await cur.fetchone()

    async def get_dishes_for_restaurants(self, restaurant_ids: list[str]) -> list[dict[str, Any]]:
        if not restaurant_ids:
            return []
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, restaurant_id, name, veg_type, jain_friendly,
                           spice_level, allergens, price, prep_minutes, rating
                    FROM dishes
                    WHERE restaurant_id = ANY(%s::text[])
                    ORDER BY restaurant_id ASC, price ASC, id ASC
                    """,
                    (restaurant_ids,),
                )
                return await cur.fetchall()

    async def get_menu_dishes(
        self,
        *,
        restaurant_id: str,
        max_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        search_term: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["restaurant_id = %s"]
        params: list[Any] = [restaurant_id]

        if max_price is not None:
            clauses.append("price <= %s")
            params.append(max_price)
        if min_spice is not None:
            clauses.append("spice_level >= %s")
            params.append(min_spice)
        if max_spice is not None:
            clauses.append("spice_level <= %s")
            params.append(max_spice)
        if search_term:
            clauses.append("LOWER(name) LIKE LOWER(%s)")
            params.append(f"%{search_term.strip()}%")

        where_sql = " AND ".join(clauses)
        sql = f"""
            SELECT id, restaurant_id, name, veg_type, jain_friendly,
                   spice_level, allergens, price, prep_minutes, rating
            FROM dishes
            WHERE {where_sql}
            ORDER BY rating DESC, price ASC, id ASC
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, tuple(params))
                return await cur.fetchall()

    async def get_dish(self, dish_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, restaurant_id, name, veg_type, jain_friendly,
                           spice_level, allergens, price, prep_minutes, rating
                    FROM dishes
                    WHERE id = %s
                    """,
                    (dish_id,),
                )
                return await cur.fetchone()
