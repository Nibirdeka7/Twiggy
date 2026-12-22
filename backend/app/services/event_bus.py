"""In-memory asyncio Pub/Sub EventBus keyed by order_id + simulator wake signal."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any


class EventBus:
    """Lightweight per-order asyncio Queue pub/sub for live order SSE streams."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._wake_event: asyncio.Event | None = None
        self._wake_loop_id: int | None = None

    def _get_wake_event(self) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
        if self._wake_event is None or self._wake_loop_id != loop_id:
            self._wake_event = asyncio.Event()
            self._wake_loop_id = loop_id
        return self._wake_event

    def wake_simulator(self) -> None:
        """Wake the order simulator immediately when a new order is placed."""
        try:
            event = self._get_wake_event()
            event.set()
        except RuntimeError:
            pass

    async def wait_for_simulator_wake(self) -> None:
        """Sleep with zero DB polling until a new order wakes the simulator."""
        event = self._get_wake_event()
        await event.wait()
        event.clear()

    def subscribe(self, order_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers[order_id].add(queue)
        return queue

    def unsubscribe(self, order_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(order_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subscribers.pop(order_id, None)

    async def publish(self, order_id: str, event: dict[str, Any]) -> None:
        subs = list(self._subscribers.get(order_id) or ())
        for queue in subs:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass


_event_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    global _event_bus
    if _event_bus is None:
        _event_bus = EventBus()
    return _event_bus
