"""Raw parameterized SQL repository for orders, order_items, and order_events."""

from __future__ import annotations

from typing import Any, Callable

from psycopg_pool import AsyncConnectionPool

from app.core.exceptions import DomainError
from app.repositories.group_repo import mark_group_cart_inactive

CANCELLABLE_STATUSES = ("PLACED", "ACCEPTED")
ACTIVE_ORDER_STATUSES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY")

NEXT_STATUS_MAP: dict[str, tuple[str, str]] = {
    "PLACED": ("ACCEPTED", "Restaurant accepted your order."),
    "ACCEPTED": ("PREPARING", "Kitchen is preparing your food."),
    "PREPARING": ("OUT_FOR_DELIVERY", "Delivery partner picked up your order."),
    "OUT_FOR_DELIVERY": ("DELIVERED", "Order delivered. Enjoy your meal!"),
}


class OrderRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get_order_by_idempotency_key(
        self, user_id: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT o.id
                    FROM orders o
                    WHERE o.idempotency_key = %s AND o.user_id = %s
                    """,
                    (idempotency_key, user_id),
                )
                return await cur.fetchone()

    async def place_order_tx(
        self,
        *,
        user_id: str,
        confirmation_id: str,
        confirm_high_value: bool,
        delivery_address: str | None,
        fallback_address: str = "",
        idempotency_key: str | None,
        validate_callback: Callable[
            [dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any] | None], None
        ],
        cached_restaurant_lookup: Callable[[str], Any] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        """Atomically validate confirmation, lock rows, create order, and clear cart.

        Returns (order_row, order_items_rows, was_idempotent_replay).
        """
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    if idempotency_key:
                        await cur.execute(
                            """
                            SELECT o.id, o.user_id, o.restaurant_id, o.status,
                                   o.subtotal_inr, o.delivery_fee_inr, o.total_inr,
                                   o.eta_mins, o.delivery_address, o.created_at, o.updated_at,
                                   r.name AS restaurant_name
                            FROM orders o
                            JOIN restaurants r ON r.id = o.restaurant_id
                            WHERE o.idempotency_key = %s AND o.user_id = %s
                            """,
                            (idempotency_key, user_id),
                        )
                        existing = await cur.fetchone()
                        if existing:
                            await cur.execute(
                                """
                                SELECT dish_id, dish_name, unit_price_inr, quantity, added_by_name
                                FROM order_items
                                WHERE order_id = %s
                                ORDER BY dish_name ASC, dish_id ASC
                                """,
                                (existing["id"],),
                            )
                            return existing, await cur.fetchall(), True

                    # Lock the confirmation row without filtering by user_id so we can
                    # distinguish CONFIRMATION_NOT_FOUND (404) from CONFIRMATION_FORBIDDEN (403).
                    await cur.execute(
                        """
                        SELECT *, NOW() AS db_now
                        FROM order_confirmations
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (confirmation_id,),
                    )
                    conf = await cur.fetchone()
                    if not conf:
                        raise DomainError(
                            code="CONFIRMATION_NOT_FOUND",
                            message=f"Confirmation '{confirmation_id}' was not found.",
                            status_code=404,
                        )
                    if str(conf["user_id"]) != user_id:
                        raise DomainError(
                            code="CONFIRMATION_FORBIDDEN",
                            message="You do not have permission to use this confirmation.",
                            status_code=403,
                        )
                    if conf["used_at"] is not None:
                        raise DomainError(
                            code="CONFIRMATION_ALREADY_USED",
                            message="This confirmation has already been used to place an order.",
                            status_code=409,
                        )
                    if conf["expires_at"] <= conf["db_now"]:
                        raise DomainError(
                            code="CONFIRMATION_EXPIRED",
                            message="This confirmation has expired. Please call preview_order again.",
                            status_code=409,
                        )

                    # Lock the user's cart row to serialize concurrent mutations.
                    await cur.execute(
                        """
                        SELECT id, restaurant_id
                        FROM carts
                        WHERE user_id = %s
                        FOR UPDATE
                        """,
                        (user_id,),
                    )
                    cart = await cur.fetchone()
                    if not cart or not cart.get("restaurant_id"):
                        raise DomainError(
                            code="CONFIRMATION_STALE_CART",
                            message="Your cart is empty or changed since preview_order.",
                            status_code=409,
                        )

                    restaurant: dict[str, Any] | None = None
                    if cached_restaurant_lookup is not None:
                        restaurant = await cached_restaurant_lookup(conf["restaurant_id"])
                    if restaurant is None:
                        await cur.execute(
                            """
                            SELECT id, name, is_open
                            FROM restaurants
                            WHERE id = %s
                            """,
                            (conf["restaurant_id"],),
                        )
                        restaurant = await cur.fetchone()
                    if not restaurant:
                        raise DomainError(
                            code="RESTAURANT_NOT_FOUND",
                            message=f"Restaurant '{conf['restaurant_id']}' not found.",
                            status_code=404,
                        )

                    await cur.execute(
                        """
                        SELECT ci.dish_id, ci.quantity, ci.added_by_name,
                               d.name AS dish_name, d.veg_type, d.jain_friendly,
                               d.allergens, d.price AS unit_price_inr, d.restaurant_id
                        FROM cart_items ci
                        JOIN dishes d ON d.id = ci.dish_id
                        WHERE ci.cart_id = %s
                        ORDER BY d.id ASC
                        """,
                        (cart["id"],),
                    )
                    cart_items = await cur.fetchall()
                    if not cart_items or str(cart["restaurant_id"]) != str(conf["restaurant_id"]):
                        raise DomainError(
                            code="CONFIRMATION_STALE_CART",
                            message="Your cart changed since preview_order. Please preview again.",
                            status_code=409,
                        )

                    # Lock any active group session bound to this cart inside the same transaction.
                    group_ctx: dict[str, Any] | None = None
                    await cur.execute(
                        """
                        SELECT gs.id, gs.code, u.name AS host_name, up.allergens AS host_allergens
                        FROM group_sessions gs
                        JOIN users u ON u.id = gs.host_user_id
                        JOIN user_profiles up ON up.user_id = gs.host_user_id
                        WHERE gs.cart_id = %s
                          AND gs.is_active = TRUE
                          AND gs.expires_at > NOW()
                        ORDER BY gs.created_at DESC
                        LIMIT 1
                        FOR UPDATE OF gs
                        """,
                        (cart["id"],),
                    )
                    gs_row = await cur.fetchone()
                    if gs_row:
                        await cur.execute(
                            """
                            SELECT display_name, diet, allergens
                            FROM group_participants
                            WHERE session_id = %s
                            ORDER BY joined_at ASC, id ASC
                            """,
                            (gs_row["id"],),
                        )
                        part_rows = await cur.fetchall()
                        combined: set[str] = {
                            str(a).strip().lower()
                            for a in (gs_row.get("host_allergens") or [])
                            if str(a).strip()
                        }
                        part_diets: dict[str, str] = {}
                        for p in part_rows:
                            part_diets[p["display_name"]] = p["diet"]
                            combined.update(
                                str(a).strip().lower()
                                for a in (p.get("allergens") or [])
                                if str(a).strip()
                            )
                        group_ctx = {
                            "session_id": str(gs_row["id"]),
                            "code": gs_row["code"],
                            "host_name": gs_row["host_name"],
                            "participants": part_diets,
                            "combined_allergens": sorted(combined),
                        }

                    # Service-level validation (open check, host/participant diet + union allergens, cart_hash, >₹2,000 gate)
                    validate_callback(conf, cart_items, restaurant, group_ctx)

                    effective_address = (
                        (delivery_address or "").strip()
                        or (conf.get("delivery_address") or "").strip()
                        or (fallback_address or "").strip()
                    )

                    await cur.execute(
                        """
                        INSERT INTO orders (
                            user_id, restaurant_id, confirmation_id, idempotency_key,
                            status, subtotal_inr, delivery_fee_inr, total_inr,
                            eta_mins, delivery_address
                        )
                        VALUES (%s, %s, %s, %s, 'PLACED', %s, %s, %s, %s, %s)
                        RETURNING id, user_id, restaurant_id, status,
                                  subtotal_inr, delivery_fee_inr, total_inr,
                                  eta_mins, delivery_address, created_at, updated_at
                        """,
                        (
                            user_id,
                            conf["restaurant_id"],
                            confirmation_id,
                            idempotency_key,
                            int(conf["subtotal_inr"]),
                            int(conf["delivery_fee_inr"]),
                            int(conf["total_inr"]),
                            int(conf["eta_mins"]),
                            effective_address,
                        ),
                    )
                    order_row = await cur.fetchone()
                    order_row["restaurant_name"] = restaurant["name"]
                    order_id = order_row["id"]

                    order_items_rows: list[dict[str, Any]] = []
                    for item in cart_items:
                        await cur.execute(
                            """
                            INSERT INTO order_items (order_id, dish_id, dish_name, unit_price_inr, quantity, added_by_name)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            (
                                order_id,
                                item["dish_id"],
                                item["dish_name"],
                                int(item["unit_price_inr"]),
                                int(item["quantity"]),
                                item.get("added_by_name"),
                            ),
                        )
                        order_items_rows.append(
                            {
                                "dish_id": item["dish_id"],
                                "dish_name": item["dish_name"],
                                "unit_price_inr": int(item["unit_price_inr"]),
                                "quantity": int(item["quantity"]),
                                "added_by_name": item.get("added_by_name"),
                            }
                        )

                    if group_ctx is not None:
                        await cur.execute(
                            """
                            UPDATE group_sessions
                            SET placed_order_id = %s, is_active = FALSE
                            WHERE id = %s
                            """,
                            (order_id, group_ctx["session_id"]),
                        )
                        mark_group_cart_inactive(str(cart["id"]))

                    await cur.execute(
                        """
                        INSERT INTO order_events (order_id, status, note)
                        VALUES (%s, 'PLACED', 'Order placed and sent to restaurant.')
                        """,
                        (order_id,),
                    )
                    await cur.execute(
                        "UPDATE order_confirmations SET used_at = NOW() WHERE id = %s",
                        (confirmation_id,),
                    )
                    await cur.execute(
                        "DELETE FROM cart_items WHERE cart_id = %s",
                        (cart["id"],),
                    )
                    await cur.execute(
                        "UPDATE carts SET restaurant_id = NULL, updated_at = NOW() WHERE id = %s",
                        (cart["id"],),
                    )
                    return order_row, order_items_rows, False

    async def list_orders(self, user_id: str) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT o.id, o.user_id, o.restaurant_id, o.status,
                           o.subtotal_inr, o.delivery_fee_inr, o.total_inr,
                           o.eta_mins, o.delivery_address, o.created_at, o.updated_at,
                           r.name AS restaurant_name
                    FROM orders o
                    JOIN restaurants r ON r.id = o.restaurant_id
                    WHERE o.user_id = %s
                    ORDER BY o.created_at DESC
                    """,
                    (user_id,),
                )
                orders = await cur.fetchall()
                if not orders:
                    return [], {}

                order_ids = [o["id"] for o in orders]
                await cur.execute(
                    """
                    SELECT order_id, dish_id, dish_name, unit_price_inr, quantity, added_by_name
                    FROM order_items
                    WHERE order_id = ANY(%s::uuid[])
                    ORDER BY dish_name ASC, dish_id ASC
                    """,
                    (order_ids,),
                )
                items_by_order: dict[str, list[dict[str, Any]]] = {}
                for row in await cur.fetchall():
                    items_by_order.setdefault(str(row["order_id"]), []).append(row)
                return orders, items_by_order

    async def get_order_with_events(
        self, order_id: str, user_id: str
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, Any]]]:
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT o.id, o.user_id, o.restaurant_id, o.status,
                           o.subtotal_inr, o.delivery_fee_inr, o.total_inr,
                           o.eta_mins, o.delivery_address, o.created_at, o.updated_at,
                           NOW() AS db_now,
                           r.name AS restaurant_name
                    FROM orders o
                    JOIN restaurants r ON r.id = o.restaurant_id
                    WHERE o.id = %s AND o.user_id = %s
                    """,
                    (order_id, user_id),
                )
                order = await cur.fetchone()
                if not order:
                    return None, [], []

                await cur.execute(
                    """
                    SELECT dish_id, dish_name, unit_price_inr, quantity, added_by_name
                    FROM order_items
                    WHERE order_id = %s
                    ORDER BY dish_name ASC, dish_id ASC
                    """,
                    (order_id,),
                )
                items = await cur.fetchall()

                await cur.execute(
                    """
                    SELECT status, note, created_at
                    FROM order_events
                    WHERE order_id = %s
                    ORDER BY created_at ASC, id ASC
                    """,
                    (order_id,),
                )
                events = await cur.fetchall()
                return order, items, events

    async def cancel_order_tx(
        self,
        *,
        order_id: str,
        user_id: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        SELECT o.id, o.status, o.user_id, r.name AS restaurant_name
                        FROM orders o
                        JOIN restaurants r ON r.id = o.restaurant_id
                        WHERE o.id = %s AND o.user_id = %s
                        FOR UPDATE OF o
                        """,
                        (order_id, user_id),
                    )
                    order = await cur.fetchone()
                    if not order:
                        raise DomainError(
                            code="ORDER_NOT_FOUND",
                            message=f"Order '{order_id}' was not found.",
                            status_code=404,
                        )
                    if order["status"] not in CANCELLABLE_STATUSES:
                        raise DomainError(
                            code="ORDER_NOT_CANCELLABLE",
                            message=(
                                f"Cannot cancel order in '{order['status']}' status. "
                                "Orders can only be cancelled while PLACED or ACCEPTED."
                            ),
                            status_code=409,
                            details={"order_id": str(order_id), "status": order["status"]},
                        )

                    note = (reason or "Cancelled by user.").strip()
                    await cur.execute(
                        """
                        UPDATE orders
                        SET status = 'CANCELLED', updated_at = NOW()
                        WHERE id = %s
                        RETURNING updated_at
                        """,
                        (order_id,),
                    )
                    updated = await cur.fetchone()
                    await cur.execute(
                        """
                        INSERT INTO order_events (order_id, status, note)
                        VALUES (%s, 'CANCELLED', %s)
                        RETURNING created_at
                        """,
                        (order_id, note),
                    )
                    event = await cur.fetchone()
                    return {
                        "order_id": str(order_id),
                        "status": "CANCELLED",
                        "restaurant_name": order["restaurant_name"],
                        "cancelled_at": updated["updated_at"],
                        "event_timestamp": event["created_at"],
                        "note": note,
                    }

    async def advance_due_orders(self, interval_seconds: int = 15) -> list[dict[str, Any]]:
        """Advance active orders stuck in a state >= interval_seconds to their next status."""
        transitions: list[dict[str, Any]] = []
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        SELECT id, status, eta_mins
                        FROM orders
                        WHERE status = ANY(%s::text[])
                          AND updated_at <= NOW() - make_interval(secs => %s)
                        ORDER BY updated_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 50
                        """,
                        (list(ACTIVE_ORDER_STATUSES), interval_seconds),
                    )
                    due_rows = await cur.fetchall()
                    for row in due_rows:
                        next_pair = NEXT_STATUS_MAP.get(row["status"])
                        if not next_pair:
                            continue
                        next_status, note = next_pair
                        await cur.execute(
                            """
                            UPDATE orders
                            SET status = %s, updated_at = NOW()
                            WHERE id = %s
                            RETURNING updated_at
                            """,
                            (next_status, row["id"]),
                        )
                        updated = await cur.fetchone()
                        await cur.execute(
                            """
                            INSERT INTO order_events (order_id, status, note)
                            VALUES (%s, %s, %s)
                            RETURNING created_at
                            """,
                            (row["id"], next_status, note),
                        )
                        ev = await cur.fetchone()
                        transitions.append(
                            {
                                "order_id": str(row["id"]),
                                "status": next_status,
                                "note": note,
                                "timestamp": ev["created_at"].isoformat(),
                                "updated_at": updated["updated_at"].isoformat(),
                                "eta_mins": int(row["eta_mins"]),
                            }
                        )
        return transitions

    async def has_active_orders(self) -> bool:
        """Return True if at least one order is in a non-terminal status."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM orders
                        WHERE status = ANY(%s::text[])
                    ) AS has_active
                    """,
                    (list(ACTIVE_ORDER_STATUSES),),
                )
                row = await cur.fetchone()
                return bool(row and row["has_active"])
