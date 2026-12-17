"""Sign up, log in, log out, current account, consent."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.models import User
from app.privacy.export import iso
from app.security import auth
from app.web.deps import (
    CACHE_NO_STORE,
    CACHE_PRIVATE,
    CONSENT_VERSION,
    consented,
    current_user,
    get_db,
    respond,
)
from app.web.errors import APP_REALM, ApiError, validation_error

router = APIRouter(tags=["auth"])


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=32)


def me_view(user: User) -> dict[str, Any]:
    consent = None
    if user.consent_version and user.consent_at is not None:
        consent = {"version": user.consent_version, "consent_at": iso(user.consent_at)}
    return {
        "id": str(user.id),
        "created_at": iso(user.created_at),
        "consent": consent,
        "consent_current": consented(user),
    }


def _session_body(session: Session, user: User, token: str) -> dict[str, Any]:
    claims = auth.decode_token(token)
    session.refresh(user)
    return {
        "token": token,
        "token_type": "Bearer",
        "expires_at": iso(datetime.fromtimestamp(int(claims["exp"]), tz=UTC)),
        "user": me_view(user),
    }


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/auth/signup", status_code=201)
def signup(body: Credentials, request: Request, session: Session = Depends(get_db)):
    try:
        user = auth.signup(session, body.email, body.password, client_ip=_client_ip(request))
    except auth.InvalidEmail:
        raise validation_error("email", "Enter a valid email address.") from None
    except auth.WeakPassword:
        raise validation_error("password", "Use 10 to 128 characters.") from None
    except auth.EmailTaken:
        raise ApiError(
            409, "email_taken", "An account with this email already exists; log in instead."
        ) from None
    token = auth.issue_token(user.id, session_version=user.session_version or 0)
    session.commit()
    return respond(_session_body(session, user, token), 201, CACHE_NO_STORE)


@router.post("/auth/login")
def login(body: Credentials, request: Request, session: Session = Depends(get_db)):
    try:
        user = auth.authenticate(session, body.email, body.password, client_ip=_client_ip(request))
    except auth.InvalidCredentials:
        raise ApiError(
            401,
            "invalid_credentials",
            "Email or password is incorrect.",
            headers={"WWW-Authenticate": APP_REALM},
        ) from None
    token = auth.issue_token(user.id, session_version=user.session_version or 0)
    session.commit()
    return respond(_session_body(session, user, token), 200, CACHE_NO_STORE)


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return respond(me_view(user), 200, CACHE_PRIVATE)


@router.post("/auth/logout", status_code=204)
def logout(user: User = Depends(current_user), session: Session = Depends(get_db)):
    # Stateless JWTs: bumping session_version refuses this token (and the account's other
    # sessions) from now on.
    auth.revoke_sessions(session, user)
    session.commit()
    return Response(status_code=204)


@router.post("/consent", tags=["consent"])
def record_consent(
    body: ConsentRequest, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    if body.version != CONSENT_VERSION:
        raise validation_error("version", f"Accept the current notice version {CONSENT_VERSION}.")
    user.consent_version = body.version
    user.consent_at = datetime.now(UTC)
    session.commit()
    return respond({"version": user.consent_version, "consent_at": iso(user.consent_at)})
