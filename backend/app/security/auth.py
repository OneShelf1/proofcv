"""Web-app sign-up and login: argon2id passwords, HS256 session JWTs.

The email is never stored in clear: ``users.email_hash`` (keyed HMAC) is the lookup key and
the login address itself is stored encrypted in ``users.email_enc``. Sign-up also seeds the
profile email (``contacts.email_enc``); the candidate may later change or clear that one
without touching the login email. Failed logins take about the same time whether or not the
email exists (an unknown email is checked against a dummy hash) and raise the same
:class:`InvalidCredentials`.

Throttling: pass ``client_ip`` to ``signup`` / ``login`` / ``authenticate`` so attempts are
counted per IP; failed logins are always counted per email hash (``app.security.ratelimit``).

Sessions: tokens carry ``sv`` = ``users.session_version``. ``revoke_sessions`` (log out
everywhere) and ``change_password`` bump it, which invalidates every earlier token.
"""

from __future__ import annotations

import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import User
from app.domain import ContactInfo
from app.security import contacts, ratelimit
from app.security.crypto import decrypt_str, email_hash, encrypt_str
from app.security.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    dummy_hash,
    hash_password,
    needs_rehash,
    verify_password,
)

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "proofcv"
JWT_AUDIENCE = "proofcv-web"
MIN_JWT_SECRET_BYTES = 32
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    """Base class. Messages never contain the email or password."""


class InvalidEmail(AuthError):  # noqa: N818
    pass


class WeakPassword(AuthError):  # noqa: N818
    pass


class EmailTaken(AuthError):  # noqa: N818
    pass


class InvalidCredentials(AuthError):  # noqa: N818
    """Unknown email or wrong password (deliberately indistinguishable)."""


class InvalidToken(AuthError):  # noqa: N818
    """Session token missing, malformed, expired or signed with another secret."""


class AuthConfigError(RuntimeError):
    """JWT_SECRET is missing or too short."""


# --------------------------------------------------------------------------- sign-up / login


def validate_password(password: object) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at most {MAX_PASSWORD_LENGTH} characters")
    return password


def validate_email(email: object) -> str:
    if not isinstance(email, str):
        raise InvalidEmail("email is required")
    email = email.strip()
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise InvalidEmail("email address is not valid")
    return email


def signup(
    session: Session,
    email: str,
    password: str,
    *,
    consent_version: str | None = None,
    client_ip: str | None = None,
) -> User:
    """Create a user with an argon2id password hash and the email encrypted (``users.email_enc``
    as the login email, and seeded into ``contacts`` as the profile email).

    Flushes; the caller commits. Raises InvalidEmail, WeakPassword or EmailTaken, or 429
    (HTTPException) when ``client_ip`` is over its attempt limit.
    ``consent_version`` (optional) records consent with the current timestamp.
    """
    ratelimit.check_ip(client_ip)
    email = validate_email(email)
    validate_password(password)
    hashed_email = email_hash(email)
    if session.scalar(select(User.id).where(User.email_hash == hashed_email)) is not None:
        raise EmailTaken("an account with this email already exists")

    user = User(
        email_hash=hashed_email,
        email_enc=encrypt_str(email),
        password_hash=hash_password(password),
        session_version=0,
    )
    if consent_version is not None:
        user.consent_version = consent_version
        user.consent_at = datetime.now(UTC)
    try:
        with session.begin_nested():
            session.add(user)
            session.flush()
    except IntegrityError:
        # Lost a race with a concurrent sign-up for the same email.
        raise EmailTaken("an account with this email already exists") from None
    contacts.save_contact(session, user.id, ContactInfo(email=email))
    return user


def authenticate(
    session: Session, email: str, password: str, *, client_ip: str | None = None
) -> User:
    """The user for these credentials, or InvalidCredentials. Rehashes outdated hashes.

    Throttled before any password work: 429 (HTTPException) after 5 failures in 15 minutes for
    this email, or 20 attempts a minute from ``client_ip``. A success clears the email's
    failures.
    """
    if not isinstance(email, str) or not isinstance(password, str):
        raise InvalidCredentials("invalid email or password")
    hashed_email = email_hash(email)
    ratelimit.check_login(hashed_email, client_ip)
    password = password[: MAX_PASSWORD_LENGTH + 1]
    user = session.scalar(select(User).where(User.email_hash == hashed_email))
    if user is None or user.password_hash is None:
        verify_password(dummy_hash(), password)  # same work as a real check
        ratelimit.record_login_failure(hashed_email)
        raise InvalidCredentials("invalid email or password")
    if not verify_password(user.password_hash, password):
        ratelimit.record_login_failure(hashed_email)
        raise InvalidCredentials("invalid email or password")
    ratelimit.clear_login_failures(hashed_email)
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        session.flush()
    return user


def login(
    session: Session,
    email: str,
    password: str,
    *,
    settings: Settings | None = None,
    client_ip: str | None = None,
) -> str:
    """Check the credentials and return a session JWT (HS256)."""
    user = authenticate(session, email, password, client_ip=client_ip)
    return issue_token(user.id, settings=settings, session_version=user.session_version)


def login_email(user: User) -> str | None:
    """The decrypted login email (independent of the editable contact record)."""
    return None if user.email_enc is None else decrypt_str(user.email_enc)


def revoke_sessions(session: Session, user: User) -> None:
    """Log out everywhere: every token issued so far stops working. Flushes."""
    user.session_version = (user.session_version or 0) + 1
    session.flush()


def change_password(
    session: Session,
    user: User,
    current_password: str,
    new_password: str,
    *,
    settings: Settings | None = None,
) -> str:
    """Check the current password, store the new one, revoke every session and return a new
    token. Raises InvalidCredentials or WeakPassword. Flushes; the caller commits."""
    if (
        not isinstance(current_password, str)
        or user.password_hash is None
        or not verify_password(user.password_hash, current_password[: MAX_PASSWORD_LENGTH + 1])
    ):
        raise InvalidCredentials("invalid email or password")
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    revoke_sessions(session, user)
    return issue_token(user.id, settings=settings, session_version=user.session_version)


# --------------------------------------------------------------------------- JWT


def _secret(settings: Settings | None) -> str:
    settings = settings or get_settings()
    secret = settings.jwt_secret.get_secret_value() if settings.jwt_secret else ""
    if len(secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        raise AuthConfigError(
            f"JWT_SECRET must be set to at least {MIN_JWT_SECRET_BYTES} bytes "
            "(e.g. python -c 'import secrets; print(secrets.token_urlsafe(48))')"
        )
    return secret


def issue_token(
    user_id: uuid.UUID,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
    session_version: int = 0,
) -> str:
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.session_ttl_minutes),
        "jti": secrets.token_urlsafe(16),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sv": int(session_version),
    }
    return jwt.encode(claims, _secret(settings), algorithm=JWT_ALGORITHM)


def decode_token(token: str, *, settings: Settings | None = None) -> dict[str, Any]:
    """Verified claims (signature, exp, iat, iss, aud, sub, jti) or InvalidToken."""
    secret = _secret(settings)
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["sub", "exp", "iat", "jti", "iss", "aud"]},
        )
        uuid.UUID(claims["sub"])
        if not isinstance(claims.get("sv", 0), int):
            raise TypeError("sv")
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError):
        raise InvalidToken("invalid or expired session token") from None
    return claims


def token_is_current(claims: dict[str, Any], user: User) -> bool:
    """False once the user's sessions were revoked after this token was issued."""
    return claims.get("sv", 0) == (user.session_version or 0)


def user_id_from_token(token: str, *, settings: Settings | None = None) -> uuid.UUID:
    return uuid.UUID(decode_token(token, settings=settings)["sub"])
