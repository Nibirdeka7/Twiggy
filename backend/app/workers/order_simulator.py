"""Event-driven async order lifecycle simulator (zero DB polling when no orders are active)."""

from __future__ import annotations

import asyncio
import logging

from psycopg_pool import AsyncConnectionPool

from app.repositories.order_repo import OrderRepository
from app.services.event_bus import EventBus

logger = logging.getLogger("twiggy.simulator")

STEP_INTERVAL_SECONDS = 15
POLL_INTERVAL_SECONDS = 3


async def run_order_simulator(
    pool: AsyncConnectionPool,
    event_bus: EventBus,
    *,
    step_interval_seconds: int = STEP_INTERVAL_SECONDS,
    poll_interval_seconds: float = POLL_INTERVAL_SECONDS,
) -> None:
    """Advance active orders every `step_interval_seconds`, sleeping idle when none exist."""
    repo = OrderRepository(pool)
    logger.info(
        "Order simulator started (step_interval=%ds, poll_interval=%.1fs, idle_mode=event_driven)",
        step_interval_seconds,
        poll_interval_seconds,
    )
    has_active = True  # Check once on startup for any in-flight orders
    try:
        while True:
            if not has_active:
                logger.debug("Order simulator idle — waiting for new order wake signal.")
                await event_bus.wait_for_simulator_wake()
                has_active = True

            try:
                transitions = await repo.advance_due_orders(interval_seconds=step_interval_seconds)
                for ev in transitions:
                    logger.info(
                        "Order %s transitioned to %s",
                        ev["order_id"],
                        ev["status"],
                    )
                    await event_bus.publish(ev["order_id"], ev)
                has_active = await repo.has_active_orders()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("Order simulator tick error: %s", exc)

            if has_active:
                await asyncio.sleep(poll_interval_seconds)
    except asyncio.CancelledError:
        logger.info("Order simulator stopped.")
        raise
