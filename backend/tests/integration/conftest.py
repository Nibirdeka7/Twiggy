"""Shared integration test fixtures against Neon PostgreSQL (auto-skips if DATABASE_URL unset)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.core.config import get_settings
from app.db.pool import close_pool, get_pool, open_pool
from app.main import create_app


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db_pool() -> AsyncIterator[Any]:
    if not get_settings().database_url:
        pytest.skip("DATABASE_URL is not configured for integration tests.")
    pool = await open_pool()
    try:
        yield pool
    finally:
        await close_pool()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def api_client(db_pool: Any) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def eval_user_factory(
    api_client: httpx.AsyncClient, db_pool: Any
) -> AsyncIterator[Callable[..., Any]]:
    created_ids: list[str] = []

    async def _create(
        *,
        diet: str = "nonveg",
        allergens: list[str] | None = None,
        city: str = "Bengaluru",
        budget: int = 5000,
    ) -> dict[str, str]:
        resp = await api_client.post(
            "/api/eval/token",
            json={
                "diet": diet,
                "allergens": allergens or [],
                "city": city,
                "budget": budget,
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        created_ids.append(data["user_id"])
        return data

    yield _create

    if created_ids:
        async with get_pool().connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "DELETE FROM users WHERE id = ANY(%s::uuid[])",
                    (created_ids,),
                )
