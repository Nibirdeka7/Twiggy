"""FastAPI application entrypoint mounting FastMCP at '/' LAST."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import auth, cart, chat, group, health, orders, recommendations, users
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.db.pool import close_pool, open_pool
from app.mcp.server import create_mcp_asgi_app, mcp
from app.services.event_bus import get_event_bus
from app.workers.order_simulator import run_order_simulator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("twiggy.perf").setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    pool = await open_pool()
    sim_task = asyncio.create_task(run_order_simulator(pool, get_event_bus()))
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        sim_task.cancel()
        with suppress(asyncio.CancelledError):
            await sim_task
        await close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Twiggy Genie API (v0.5)",
        version="0.5.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "mcp-protocol-version",
            "mcp-session-id",
        ],
        expose_headers=["mcp-session-id"],
    )

    register_exception_handlers(app)

    # Register REST routers and /health FIRST
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(cart.router)
    app.include_router(orders.router)
    app.include_router(chat.router)
    app.include_router(recommendations.router)
    app.include_router(group.router)

    # Mount FastMCP LAST at "/" so internal /mcp route resolves cleanly at /mcp
    app.mount("/", create_mcp_asgi_app())
    return app


app = create_app()


@app.get("/ping")
async def ping() -> dict[str, str]:
    return {"status": "ok"}