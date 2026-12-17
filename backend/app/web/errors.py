"""Error bodies for the app: every non-2xx response is a contract ``Error``.

``install_error_handlers(app)`` makes framework errors (request validation, unknown routes,
uncaught exceptions) use the same shape. Uncaught errors are logged by class name only and the
body is a fixed message: no stack trace, no exception text, no personal data ever reaches the
client or the log (exception messages can quote fact text or contact values).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("proofcv.web")

APP_REALM = 'Bearer realm="proofcv-app"'
INTERNAL_MESSAGE = "Something went wrong; try again later."
_STATUS_CODES = {
    400: "validation_error",
    401: "unauthorized",
    404: "not_found",
    405: "not_found",
    409: "invalid_transition",
    413: "file_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    428: "consent_required",
    429: "rate_limited",
    502: "upstream_unavailable",
}


class ApiError(Exception):
    """Raise from a route to answer with a contract ``Error`` body."""

    def __init__(
        self,
        status: int,
        error: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        **extra: Any,
    ):
        super().__init__(message)
        self.status = status
        self.body = {"error": error, "message": message, **extra}
        self.headers = headers or {}


def validation_error(field: str, message: str, summary: str = "Request is invalid.") -> ApiError:
    return ApiError(422, "validation_error", summary, fields=[{"field": field, "message": message}])


def not_found(message: str = "Not found.") -> ApiError:
    return ApiError(404, "not_found", message)


def _field_name(loc: tuple[Any, ...]) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header")]
    # Drop pydantic's union-branch labels (e.g. "function-after[...]").
    parts = [p for p in parts if "[" not in p]
    return ".".join(parts) or "body"


def _validation_fields(exc: RequestValidationError) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    for err in exc.errors():
        # Only the pydantic message: never the input value, which may hold personal data.
        item = {"field": _field_name(tuple(err.get("loc", ()))), "message": str(err.get("msg"))}
        if item not in fields:
            fields.append(item)
    return fields or [{"field": "body", "message": "Invalid request."}]


def _body_from_detail(status: int, detail: Any, path: str = "") -> dict[str, Any]:
    if isinstance(detail, dict) and "error" in detail:
        body = dict(detail)
        if body["error"] == "insufficient_scope":
            if path.startswith("/app"):  # /app has no scopes: keep its contract's error codes
                return {"error": "unauthorized", "message": "Not allowed."}
            body.setdefault("message", f"This key lacks the {body.get('required')} scope.")
        body.setdefault("message", body["error"].replace("_", " ").capitalize() + ".")
        return body
    code = _STATUS_CODES.get(status, "internal_error" if status >= 500 else "validation_error")
    message = detail if isinstance(detail, str) and status < 500 else None
    if code == "not_found":
        message = "Not found."
    body: dict[str, Any] = {"error": code, "message": message or INTERNAL_MESSAGE}
    if code == "validation_error":
        body["fields"] = [{"field": "body", "message": body["message"]}]
    if code == "rate_limited":
        body["retry_after_seconds"] = 60
    return body


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.body, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": "validation_error",
                "message": "Request is invalid.",
                "fields": _validation_fields(exc),
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        headers = dict(getattr(exc, "headers", None) or {})
        if exc.status_code == 401 and request.url.path.startswith("/app"):
            headers["WWW-Authenticate"] = APP_REALM
        return JSONResponse(
            status_code=exc.status_code,
            content=_body_from_detail(exc.status_code, exc.detail, request.url.path),
            headers=headers or None,
        )

    @app.exception_handler(HTTPException)
    async def _fastapi_http(request: Request, exc: HTTPException) -> JSONResponse:
        return await _http(request, exc)

    @app.exception_handler(Exception)
    async def _unexpected(_request: Request, exc: Exception) -> JSONResponse:
        # Class name only: exception text can quote facts, answers or contact values.
        logger.error("unhandled error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500, content={"error": "internal_error", "message": INTERNAL_MESSAGE}
        )
