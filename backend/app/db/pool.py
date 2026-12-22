"""psycopg3 AsyncConnectionPool configured for Neon PgBouncer transaction pooling."""

from __future__ import annotations

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import get_settings

_pool: AsyncConnectionPool | None = None


def create_pool(conninfo: str | None = None) -> AsyncConnectionPool:
    """Create a hardened async psycopg3 pool with prepare_threshold=None (required for Neon)."""
    dsn = conninfo or get_settings().database_url
    return AsyncConnectionPool(
        conninfo=dsn,
        min_size=2,
        max_size=10,
        timeout=10.0,
        reconnect_timeout=15.0,
        check=AsyncConnectionPool.check_connection,
        open=False,
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,
        },
    )


def get_pool() -> AsyncConnectionPool:
    """Return the global application connection pool."""
    global _pool
    if _pool is None:
        _pool = create_pool()
    return _pool


async def open_pool() -> AsyncConnectionPool:
    """Open the global pool on FastAPI startup."""
    pool = get_pool()
    await pool.open(wait=True)
    return pool


async def close_pool() -> None:
    """Close the global pool on FastAPI shutdown."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
