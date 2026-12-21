"""FastAPI application entrypoint mounting FastMCP at '/' LAST."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import auth, cart, chat, health
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.db.pool import close_pool, open_pool
from app.mcp.server import create_mcp_asgi_app, mcp


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await open_pool()
    async with mcp.session_manager.run():
        yield
    await close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Twiggy Genie API (v0.1)",
        version="0.1.0",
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
            "mcp-protocol-version",
            "mcp-session-id",
        ],
        expose_headers=["mcp-session-id"],
    )

    register_exception_handlers(app)

    # Register REST routers and /health FIRST
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(cart.router)
    app.include_router(chat.router)

    # Mount FastMCP LAST at "/" so internal /mcp route resolves cleanly at /mcp
    app.mount("/", create_mcp_asgi_app())
    return app


app = create_app()
