"""Raw parameterized SQL repository for users, user_tokens, and user_profiles."""

from __future__ import annotations

from typing import Any

from psycopg_pool import AsyncConnectionPool


class UserRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT u.id, u.email, u.name, u.password_hash, u.is_eval_user,
                           p.city, p.address, p.lat, p.lng, p.diet, p.allergens, p.default_budget
                    FROM users u
                    JOIN user_profiles p ON p.user_id = u.id
                    WHERE LOWER(u.email) = LOWER(%s)
                    """,
                    (email,),
                )
                return await cur.fetchone()

    async def create_user_with_profile(
        self,
        *,
        email: str,
        name: str,
        password_hash: str,
        is_eval_user: bool,
        city: str,
        address: str,
        lat: float,
        lng: float,
        diet: str,
        allergens: list[str],
        default_budget: int,
        token_hash: str,
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO users (email, name, password_hash, is_eval_user)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id, email, name, is_eval_user
                        """,
                        (email.lower(), name, password_hash, is_eval_user),
                    )
                    user_row = await cur.fetchone()
                    user_id = str(user_row["id"])

                    await cur.execute(
                        """
                        INSERT INTO user_profiles (
                            user_id, city, address, lat, lng, diet, allergens, default_budget
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s::text[], %s)
                        """,
                        (user_id, city, address, lat, lng, diet, allergens, default_budget),
                    )

                    await cur.execute(
                        """
                        INSERT INTO user_tokens (token_hash, user_id)
                        VALUES (%s, %s)
                        """,
                        (token_hash, user_id),
                    )

                    await cur.execute(
                        "INSERT INTO carts (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING",
                        (user_id,),
                    )

                    return {
                        "user_id": user_id,
                        "email": user_row["email"],
                        "name": user_row["name"],
                        "is_eval_user": bool(user_row["is_eval_user"]),
                        "city": city,
                        "address": address,
                        "lat": lat,
                        "lng": lng,
                        "diet": diet,
                        "allergens": list(allergens),
                        "default_budget": default_budget,
                    }

    async def create_token(self, token_hash: str, user_id: str) -> None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "INSERT INTO user_tokens (token_hash, user_id) VALUES (%s, %s)",
                    (token_hash, user_id),
                )

    async def get_user_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT u.id AS user_id, u.email, u.name, u.is_eval_user,
                           p.city, p.address, p.lat, p.lng, p.diet, p.allergens, p.default_budget
                    FROM user_tokens t
                    JOIN users u ON u.id = t.user_id
                    JOIN user_profiles p ON p.user_id = u.id
                    WHERE t.token_hash = %s
                    """,
                    (token_hash,),
                )
                return await cur.fetchone()

    async def count_restaurants(self) -> int:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT COUNT(*) AS cnt FROM restaurants")
                row = await cur.fetchone()
                return int(row["cnt"]) if row else 0

    async def update_profile(
        self,
        *,
        user_id: str,
        city: str,
        address: str,
        lat: float,
        lng: float,
        diet: str,
        allergens: list[str],
        default_budget: int,
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE user_profiles
                    SET city = %s,
                        address = %s,
                        lat = %s,
                        lng = %s,
                        diet = %s,
                        allergens = %s::text[],
                        default_budget = %s,
                        updated_at = NOW()
                    WHERE user_id = %s
                    RETURNING user_id, city, address, lat, lng, diet, allergens, default_budget
                    """,
                    (city, address, lat, lng, diet, allergens, default_budget, user_id),
                )
                return await cur.fetchone()

    async def count_past_orders(self, user_id: str) -> int:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT COUNT(*) AS cnt FROM orders WHERE user_id = %s",
                    (user_id,),
                )
                row = await cur.fetchone()
                return int(row["cnt"]) if row else 0
