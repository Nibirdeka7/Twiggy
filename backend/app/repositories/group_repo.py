"""Raw parameterized SQL repository for group_sessions and group_participants."""

from __future__ import annotations

from typing import Any

from psycopg_pool import AsyncConnectionPool

# Lightweight in-memory set of cart_ids with active group sessions (skips DB queries on solo orders).
active_group_cart_ids: set[str] | None = None


def clear_group_cache() -> None:
    """Clear the cached active group cart IDs (useful for tests)."""
    global active_group_cart_ids
    active_group_cart_ids = None


def mark_group_cart_active(cart_id: str) -> None:
    global active_group_cart_ids
    if active_group_cart_ids is not None and cart_id:
        active_group_cart_ids.add(str(cart_id))


def mark_group_cart_inactive(cart_id: str) -> None:
    global active_group_cart_ids
    if active_group_cart_ids is not None and cart_id:
        active_group_cart_ids.discard(str(cart_id))


def build_group_context_dict(
    *,
    session_row: dict[str, Any],
    participants: list[dict[str, Any]],
    host_allergens: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble active group context dict from session + participants (pure data assembly)."""
    base_allergens = (
        host_allergens if host_allergens is not None else list(session_row.get("host_allergens") or [])
    )
    combined: set[str] = {str(a).strip().lower() for a in base_allergens if str(a).strip()}
    participant_diets: dict[str, str] = {}
    for p in participants:
        participant_diets[p["display_name"]] = p["diet"]
        combined.update(str(a).strip().lower() for a in (p.get("allergens") or []) if str(a).strip())
    return {
        "session_id": str(session_row["id"]),
        "code": session_row["code"],
        "host_name": session_row.get("host_name") or "",
        "participants": participant_diets,
        "participant_rows": [
            {
                "display_name": p["display_name"],
                "diet": p["diet"],
                "allergens": list(p.get("allergens") or []),
            }
            for p in participants
        ],
        "combined_allergens": sorted(combined),
    }


class GroupRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get_active_session_for_host(self, host_user_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, code, host_user_id, cart_id, is_active, expires_at, created_at
                    FROM group_sessions
                    WHERE host_user_id = %s
                      AND is_active = TRUE
                      AND expires_at > NOW()
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (host_user_id,),
                )
                return await cur.fetchone()

    async def create_session(
        self,
        *,
        code: str,
        host_user_id: str,
        cart_id: str,
        ttl_seconds: int = 7200,
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO group_sessions (code, host_user_id, cart_id, is_active, expires_at)
                    VALUES (%s, %s, %s, TRUE, NOW() + make_interval(secs => %s))
                    RETURNING id, code, host_user_id, cart_id, is_active, expires_at, created_at
                    """,
                    (code, host_user_id, cart_id, ttl_seconds),
                )
                row = await cur.fetchone()
                if row and row.get("cart_id"):
                    mark_group_cart_active(str(row["cart_id"]))
                return row

    async def get_session_by_code(self, code: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT gs.id, gs.code, gs.host_user_id, gs.cart_id,
                           gs.is_active, gs.expires_at, gs.created_at,
                           gs.placed_order_id,
                           NOW() AS db_now,
                           u.name AS host_name, u.email AS host_email,
                           up.city, up.address, up.lat, up.lng,
                           up.diet AS host_diet, up.allergens AS host_allergens,
                           up.default_budget AS host_budget,
                           c.restaurant_id AS current_restaurant_id,
                           r.name AS current_restaurant_name
                    FROM group_sessions gs
                    JOIN users u ON u.id = gs.host_user_id
                    JOIN user_profiles up ON up.user_id = gs.host_user_id
                    JOIN carts c ON c.id = gs.cart_id
                    LEFT JOIN restaurants r ON r.id = c.restaurant_id
                    WHERE UPPER(gs.code) = UPPER(%s)
                    """,
                    (code.strip(),),
                )
                return await cur.fetchone()

    async def list_participants(self, session_id: str) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, session_id, display_name, diet, allergens, joined_at
                    FROM group_participants
                    WHERE session_id = %s
                    ORDER BY joined_at ASC, id ASC
                    """,
                    (session_id,),
                )
                return await cur.fetchall()

    async def upsert_participant(
        self,
        *,
        session_id: str,
        display_name: str,
        diet: str,
        allergens: list[str],
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO group_participants (session_id, display_name, diet, allergens)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (session_id, LOWER(display_name))
                    DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        diet = EXCLUDED.diet,
                        allergens = EXCLUDED.allergens,
                        joined_at = NOW()
                    RETURNING id, session_id, display_name, diet, allergens, joined_at
                    """,
                    (session_id, display_name.strip(), diet, allergens),
                )
                return await cur.fetchone()

    async def _ensure_active_group_cache(self) -> set[str]:
        global active_group_cart_ids
        if active_group_cart_ids is not None:
            return active_group_cart_ids
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT DISTINCT cart_id
                    FROM group_sessions
                    WHERE is_active = TRUE
                      AND expires_at > NOW()
                    """
                )
                rows = await cur.fetchall()
        active_group_cart_ids = {str(r["cart_id"]) for r in rows if r.get("cart_id")}
        return active_group_cart_ids

    async def get_active_group_context_for_cart(
        self,
        cart_id: str,
        host_allergens: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Return active group session diet/allergen context for `cart_id`, or None."""
        active_carts = await self._ensure_active_group_cache()
        if str(cart_id) not in active_carts:
            return None

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT gs.id, gs.code, gs.host_user_id, gs.cart_id,
                           u.name AS host_name, up.allergens AS host_allergens
                    FROM group_sessions gs
                    JOIN users u ON u.id = gs.host_user_id
                    JOIN user_profiles up ON up.user_id = gs.host_user_id
                    WHERE gs.cart_id = %s
                      AND gs.is_active = TRUE
                      AND gs.expires_at > NOW()
                    ORDER BY gs.created_at DESC
                    LIMIT 1
                    """,
                    (cart_id,),
                )
                session = await cur.fetchone()
                if not session:
                    return None
                await cur.execute(
                    """
                    SELECT display_name, diet, allergens
                    FROM group_participants
                    WHERE session_id = %s
                    ORDER BY joined_at ASC, id ASC
                    """,
                    (session["id"],),
                )
                participants = await cur.fetchall()
                return build_group_context_dict(
                    session_row=session,
                    participants=participants,
                    host_allergens=host_allergens,
                )

    async def close_session(self, *, code: str, host_user_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE group_sessions
                    SET is_active = FALSE
                    WHERE UPPER(code) = UPPER(%s) AND host_user_id = %s
                    RETURNING id, code, is_active, cart_id
                    """,
                    (code.strip(), host_user_id),
                )
                row = await cur.fetchone()
                if row and row.get("cart_id"):
                    mark_group_cart_inactive(str(row["cart_id"]))
                return row
