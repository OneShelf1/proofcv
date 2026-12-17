"""ProofCV API entry point."""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import router as api_v1_router
from app.config import APP_VERSION, get_settings
from app.db.session import get_engine
from app.web import UploadLimitMiddleware, install_error_handlers
from app.web import router as app_router

logger = logging.getLogger("proofcv")


class _PathCORSMiddleware:
    """CORS with write methods only under /app; GET-only elsewhere."""

    def __init__(self, app, origins: list[str]):
        common = {"allow_origins": origins, "allow_credentials": False}
        self._app_cors = CORSMiddleware(
            app,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "If-None-Match"],
            expose_headers=["ETag", "Location", "Content-Disposition", "Retry-After"],
            **common,
        )
        self._default_cors = CORSMiddleware(app, allow_methods=["GET"], **common)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path == "/app" or path.startswith("/app/"):
            await self._app_cors(scope, receive, send)
        else:
            await self._default_cors(scope, receive, send)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="ProofCV API", version=APP_VERSION)

    # CORS: the private /app API needs write methods from the frontend; everything else
    # (/health, public /api/v1) stays GET-only, as before.
    app.add_middleware(
        _PathCORSMiddleware,
        origins=settings.cors_origin_list,
    )
    # Request-size limits (5 MB resume upload, 10 MB LinkedIn ZIP), checked before the body is
    # read. Added after CORS so it runs inside it and 413s still carry CORS headers.
    app.add_middleware(UploadLimitMiddleware)
    # Every error is a contract Error body; internal errors never echo details or personal data.
    install_error_handlers(app)
    app.include_router(app_router)
    app.include_router(api_v1_router)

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
