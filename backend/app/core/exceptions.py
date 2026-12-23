"""Domain error hierarchy and unified REST error envelope."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolClosed, PoolTimeout

logger = logging.getLogger("twiggy.errors")


class DomainError(Exception):
    """Typed domain exception raised by services and guardrails."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


def register_exception_handlers(app: FastAPI) -> None:
    """Register unified JSON error handlers on the FastAPI app."""

    @app.exception_handler(DomainError)
    async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
        request_id = f"req_{uuid.uuid4().hex[:8]}"
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                    "request_id": request_id,
                }
            },
        )

    async def _db_unavailable_handler(_request: Request, exc: Exception) -> JSONResponse:
        request_id = f"req_{uuid.uuid4().hex[:8]}"
        logger.warning("Database unavailable (request_id=%s): %s", request_id, exc)
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "DATABASE_UNAVAILABLE",
                    "message": "Database temporarily unavailable. Please retry shortly.",
                    "details": {},
                    "request_id": request_id,
                }
            },
        )

    app.add_exception_handler(PoolTimeout, _db_unavailable_handler)
    app.add_exception_handler(PoolClosed, _db_unavailable_handler)
    app.add_exception_handler(psycopg.OperationalError, _db_unavailable_handler)
