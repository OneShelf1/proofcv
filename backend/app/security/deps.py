"""FastAPI dependencies: API-key auth with scopes (``/api/v1``) and session-JWT auth (web app).

Errors are ``HTTPException`` whose ``detail`` is the contract ``Error`` body (a dict); the app's
HTTPException handler should return ``detail`` as the JSON body when it is a dict.

- 401 ``{"error": "unauthorized", "message": ...}`` with ``WWW-Authenticate: Bearer
  realm="proofcv"`` for a missing, malformed, unknown or revoked key/token.
- 403 ``{"error": "insufficient_scope", "required": "<scope>"}`` with a challenge naming it.
- 429 from :mod:`app.security.ratelimit`.

``HTTPBearer(auto_error=False)`` is used and the 401 raised here, because some FastAPI
versions answer a missing header with ``403 Not authenticated``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db.models import User
from app.db.session import get_session
from app.security import ratelimit
from app.security.apikeys import touch_key, verify_key
from app.security.auth import InvalidToken, decode_token, token_is_current
from app.security.scopes import ALL_SCOPES, missing_scope

REALM = 'Bearer realm="proofcv"'

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class ApiPrincipal:
    """The caller of an ``/api/v1`` request: one API key of one candidate."""

    key_id: uuid.UUID
    user_id: uuid.UUID
    key_name: str
    scopes: frozenset[str]

    def has(self, scope: str) -> bool:
        return scope in self.scopes


def unauthorized(message: str = "Missing or invalid API key.") -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"error": "unauthorized", "message": message},
        headers={"WWW-Authenticate": REALM},
    )


def insufficient_scope(scope: str) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={"error": "insufficient_scope", "required": scope},
        headers={
            "WWW-Authenticate": f'{REALM}, error="insufficient_scope", scope="{scope}"',
        },
    )


def _token(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    if credentials is None or credentials.scheme.lower() != "bearer":
        return None
    token = credentials.credentials.strip()
    return token or None


def authenticate_api_key(
    session: Session,
    credentials: HTTPAuthorizationCredentials | None,
    required: tuple[str, ...] = (),
    *,
    rate_limit: bool = True,
) -> ApiPrincipal:
    """Verify the key, count it against the per-minute limit, then check scopes.

    Order: 401 (bad key) -> 429 (rate limit, before any DB write; a 429 is not counted, a 403
    is) -> ``last_used_at`` update -> 403 (missing scope). ``last_used_at`` is written and
    committed only when it is more than a minute old, so a flood costs reads, not writes.
    """
    token = _token(credentials)
    if token is None:
        raise unauthorized()
    row = verify_key(session, token, touch=False)
    if row is None:
        raise unauthorized()
    principal = ApiPrincipal(
        key_id=row.id, user_id=row.user_id, key_name=row.name, scopes=frozenset(row.scopes)
    )
    if rate_limit:
        ratelimit.check(principal.key_id)
    if touch_key(session, row):
        session.commit()  # persist last_used_at
    scope = missing_scope(principal.scopes, required)
    if scope is not None:
        raise insufficient_scope(scope)
    return principal


def require_scopes(*scopes: str, rate_limit: bool = True) -> Callable[..., ApiPrincipal]:
    """Dependency factory: ``principal = Depends(require_scopes("profile:read"))``.

    With no scopes, any valid key passes (``GET /meta``). Applies the 30/min limit unless
    ``rate_limit=False``; do not also call ``ratelimit.check`` for the same request.
    """
    unknown = [s for s in scopes if s not in ALL_SCOPES]
    if unknown:
        raise ValueError(f"unknown scopes: {unknown}")
    required = tuple(scopes)

    def dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
        session: Session = Depends(get_session),
    ) -> ApiPrincipal:
        return authenticate_api_key(session, credentials, required, rate_limit=rate_limit)

    dependency.__name__ = "require_scopes_" + "_".join(s.replace(":", "_") for s in scopes)
    return dependency


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: Session = Depends(get_session),
) -> User:
    """Dependency for the web app: the user of a valid session JWT (from ``auth.login``).

    401 for a bad or expired token, a deleted user, or a token issued before the user's
    sessions were revoked (password change, log out everywhere).
    """
    token = _token(credentials)
    if token is None:
        raise unauthorized("Missing or invalid session token.")
    try:
        claims = decode_token(token)
    except InvalidToken:
        raise unauthorized("Missing or invalid session token.") from None
    user = session.get(User, uuid.UUID(claims["sub"]))
    if user is None or not token_is_current(claims, user):  # deleted or revoked since issued
        raise unauthorized("Missing or invalid session token.")
    return user
