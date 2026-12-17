"""Scoped, hashed, revocable API keys.

A key is ``pcv_live_`` + ``secrets.token_urlsafe(32)``. Only its SHA-256 hex digest and the
first 12 characters (for display) are stored; the plaintext is returned once, at creation.
A high-entropy random key needs no slow hash: SHA-256 lets the lookup use the unique index.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ApiKey
from app.security.scopes import ALL_SCOPES, normalise_scopes

__all__ = [
    "ALL_SCOPES",
    "KEY_PREFIX",
    "PREFIX_LENGTH",
    "create_key",
    "hash_key",
    "list_keys",
    "revoke_key",
    "touch_key",
    "verify_key",
]

KEY_PREFIX = "pcv_live_"
PREFIX_LENGTH = 12
MAX_NAME_LENGTH = 100
# token_urlsafe(32) is 43 characters; allow a little slack, reject anything absurd early.
_MAX_KEY_LENGTH = 128
# last_used_at is only rewritten when older than this (a flood costs reads, not writes).
TOUCH_INTERVAL = timedelta(seconds=60)


def hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def generate_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def create_key(
    session: Session, user_id: uuid.UUID, name: str, scopes: Iterable[str]
) -> tuple[str, ApiKey]:
    """Create a key. Returns (plaintext, row); the plaintext is never stored. Flushes."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("key name is required")
    name = name.strip()
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"key name must be at most {MAX_NAME_LENGTH} characters")
    clean_scopes = normalise_scopes(scopes)

    plaintext = generate_key()
    row = ApiKey(
        user_id=user_id,
        name=name,
        key_hash=hash_key(plaintext),
        prefix=plaintext[:PREFIX_LENGTH],
        scopes=clean_scopes,
    )
    session.add(row)
    session.flush()
    return plaintext, row


def key_info(row: ApiKey) -> dict[str, Any]:
    """Public view of a key: never the hash."""
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scopes": list(row.scopes),
        "created_at": row.created_at,
        "last_used_at": row.last_used_at,
        "revoked_at": row.revoked_at,
    }


def list_keys(session: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.created_at, ApiKey.id)
    )
    return [key_info(row) for row in rows]


def revoke_key(session: Session, user_id: uuid.UUID, key_id: uuid.UUID) -> bool:
    """Revoke one of the user's keys. False if no such key for this user. Idempotent."""
    row = session.scalar(select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user_id))
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        session.flush()
    return True


def looks_like_key(plaintext: object) -> bool:
    return (
        isinstance(plaintext, str)
        and plaintext.startswith(KEY_PREFIX)
        and len(KEY_PREFIX) < len(plaintext) <= _MAX_KEY_LENGTH
    )


def verify_key(session: Session, plaintext: str, *, touch: bool = True) -> ApiKey | None:
    """The active key row for ``plaintext``, or None (malformed, unknown or revoked).

    Updates ``last_used_at`` when ``touch`` (flush only; the caller commits).
    """
    if not looks_like_key(plaintext):
        return None
    digest = hash_key(plaintext)
    row = session.scalar(select(ApiKey).where(ApiKey.key_hash == digest))
    if row is None or not hmac.compare_digest(row.key_hash, digest):
        return None
    if row.revoked_at is not None:
        return None
    if touch:
        touch_key(session, row, force=True)
    return row


def touch_key(
    session: Session, row: ApiKey, *, now: datetime | None = None, force: bool = False
) -> bool:
    """Set ``last_used_at`` if it is unset or older than TOUCH_INTERVAL (or ``force``).

    Returns True when it changed (flushed; the caller commits).
    """
    now = now or datetime.now(UTC)
    last = getattr(row, "last_used_at", None)
    if not force and last is not None and now - last < TOUCH_INTERVAL:
        return False
    row.last_used_at = now
    session.flush()
    return True
