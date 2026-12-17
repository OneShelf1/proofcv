"""Dependencies shared by the ``/app`` routes (overridable in tests)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.ai import get_provider
from app.config import get_settings
from app.db.models import User
from app.db.session import get_session
from app.security.deps import current_user as _current_user
from app.tailor.jobs import JobPulseClient
from app.web.errors import ApiError

# The data-notice version POST /app/consent must send (GET /app/meta consent_version).
CONSENT_VERSION = "2026-12-01"
RESUME_UPLOAD_MAX_BYTES = 5 * 1024 * 1024
LINKEDIN_ZIP_MAX_BYTES = 10 * 1024 * 1024
BRAINDUMP_MAX_CHARS = 20000
RESUMES_PER_DAY = 20

CACHE_PRIVATE = {"Cache-Control": "private, no-cache"}
CACHE_NO_STORE = {"Cache-Control": "no-store"}


def get_db(session: Session = Depends(get_session)) -> Session:
    return session


def get_ai_provider() -> Any:
    """The configured AI provider (``AI_PROVIDER``); tests override this."""
    return get_provider()


def get_jobs_client() -> Any:
    """JobPulse client with the server's own key; tests override this."""
    return JobPulseClient(get_settings())


def get_github_client() -> Any:
    """``None`` lets the importer open its own httpx client; tests may override."""
    return None


def current_user(user: User = Depends(_current_user)) -> User:
    return user


def consented(user: User) -> bool:
    return user.consent_version == CONSENT_VERSION and user.consent_at is not None


def require_consent(user: User = Depends(current_user)) -> User:
    """428 ``consent_required`` until the current data notice was accepted."""
    if not consented(user):
        raise ApiError(
            428,
            "consent_required",
            "Please read and accept the data notice before importing.",
            consent_version=CONSENT_VERSION,
        )
    return user


def respond(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content=body, headers=headers)
