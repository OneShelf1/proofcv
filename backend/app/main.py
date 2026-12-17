"""ProofCV API entry point."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import APP_VERSION, get_settings
from app.db.session import get_engine

logger = logging.getLogger("proofcv")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="ProofCV API", version=APP_VERSION)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, str]:
        """Liveness check for Render. Never touches the database (Neon may be asleep)."""
        return {"status": "ok", "version": APP_VERSION}

    @app.get("/health/db", tags=["meta"])
    def health_db() -> JSONResponse:
        """Readiness check: runs SELECT 1. Errors are not echoed (no URLs or driver text)."""
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001 - any failure means "not ready"
            # Log only the exception class: driver messages can contain host or user names.
            logger.warning("database health check failed: %s", type(exc).__name__)
            return JSONResponse(status_code=503, content={"status": "error"})
        return JSONResponse(status_code=200, content={"status": "ok"})

    return app


app = create_app()
