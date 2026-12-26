"""Raw parameterized SQL repository for order_confirmations."""

from __future__ import annotations

from typing import Any

from psycopg_pool import AsyncConnectionPool


class ConfirmationRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def create_confirmation(
        self,
        *,
        confirmation_id: str,
        user_id: str,
        restaurant_id: str,
        cart_hash: str,
        subtotal_inr: int,
        delivery_fee_inr: int,
        total_inr: int,
        eta_mins: int,
        requires_high_value_reconfirm: bool,
        delivery_address: str = "",
        ttl_seconds: int = 300,
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO order_confirmations (
                        id, user_id, restaurant_id, cart_hash,
                        subtotal_inr, delivery_fee_inr, total_inr, eta_mins,
                        requires_high_value_reconfirm, delivery_address, expires_at
                    )
                    VALUES (
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, NOW() + make_interval(secs => %s)
                    )
                    RETURNING id, user_id, restaurant_id, cart_hash,
                              subtotal_inr, delivery_fee_inr, total_inr, eta_mins,
                              requires_high_value_reconfirm, delivery_address,
                              expires_at, used_at, created_at
                    """,
                    (
                        confirmation_id,
                        user_id,
                        restaurant_id,
                        cart_hash,
                        subtotal_inr,
                        delivery_fee_inr,
                        total_inr,
                        eta_mins,
                        requires_high_value_reconfirm,
                        delivery_address,
                        ttl_seconds,
                    ),
                )
                return await cur.fetchone()

    async def get_active_confirmation(
        self,
        user_id: str,
        *,
        cart_hash: str | None = None,
    ) -> dict[str, Any] | None:
        """Return the latest unexpired, unused confirmation for a user (optionally matching cart_hash)."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, user_id, restaurant_id, cart_hash,
                           subtotal_inr, delivery_fee_inr, total_inr, eta_mins,
                           requires_high_value_reconfirm, delivery_address,
                           expires_at,
                           GREATEST(0, EXTRACT(EPOCH FROM (expires_at - NOW()))::int) AS expires_in_seconds
                    FROM order_confirmations
                    WHERE user_id = %s
                      AND used_at IS NULL
                      AND expires_at > NOW()
                      AND (%s::text IS NULL OR cart_hash = %s::text)
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (user_id, cart_hash, cart_hash),
                )
                return await cur.fetchone()

    async def invalidate_active_confirmations(self, user_id: str) -> int:
        """Expire all unused active confirmations for a user after any cart mutation."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE order_confirmations
                    SET expires_at = NOW()
                    WHERE user_id = %s
                      AND used_at IS NULL
                      AND expires_at > NOW()
                    """,
                    (user_id,),
                )
                return int(cur.rowcount or 0)
