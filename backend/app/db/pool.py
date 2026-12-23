"""psycopg3 AsyncConnectionPool configured for Neon PgBouncer transaction pooling."""

from __future__ import annotations

import asyncio

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import get_settings

_pool: AsyncConnectionPool | None = None


async def check_connection_fast(conn: AsyncConnection) -> None:
    """Bounded 6s connection check so dead Neon sockets fail fast without killing slow cold wakes."""
    await asyncio.wait_for(AsyncConnectionPool.check_connection(conn), timeout=6.0)


def create_pool(conninfo: str | None = None) -> AsyncConnectionPool:
    """Create a hardened async psycopg3 pool with prepare_threshold=None (required for Neon)."""
    dsn = conninfo or get_settings().database_url
    return AsyncConnectionPool(
        conninfo=dsn,
        min_size=2,
        max_size=10,
        timeout=25.0,
        reconnect_timeout=20.0,
        max_idle=120.0,
        max_lifetime=300.0,
        check=check_connection_fast,
        open=False,
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,
            "connect_timeout": 3,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
        },
    )


def get_pool() -> AsyncConnectionPool:
    """Return the global application connection pool."""
    global _pool
    if _pool is None:
        _pool = create_pool()
    return _pool


async def open_pool() -> AsyncConnectionPool:
    """Open the global pool non-blockingly so slow Neon DNS/IPv6 never breaks server startup."""
    pool = get_pool()
    await pool.open(wait=False)
    return pool


async def close_pool() -> None:
    """Close the global pool on FastAPI shutdown."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
