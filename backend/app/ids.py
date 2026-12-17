"""Public ids on the wire.

The database keeps plain UUIDs. The API shows:

- resumes as ``"res_"`` + the UUID's 32 lowercase hex characters (no dashes),
- suggestions as ``"sug_"`` + the same,
- facts (and every other id) as ``str(uuid)``.

``from_*`` parse strictly: anything other than the exact prefix followed by 32 lowercase hex
characters raises ``ValueError`` (the API turns that into a 404, the same as an unknown id).
"""

from __future__ import annotations

import re
import uuid

RESUME_PREFIX = "res_"
SUGGESTION_PREFIX = "sug_"

_HEX32 = re.compile(r"[0-9a-f]{32}")


def _to_public(prefix: str, value: uuid.UUID) -> str:
    if not isinstance(value, uuid.UUID):
        raise TypeError("expected a uuid.UUID")
    return prefix + value.hex


def _from_public(prefix: str, value: str) -> uuid.UUID:
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ValueError("malformed id")
    body = value[len(prefix) :]
    if not _HEX32.fullmatch(body):
        raise ValueError("malformed id")
    return uuid.UUID(hex=body)


def to_resume_id(value: uuid.UUID) -> str:
    """``uuid`` -> ``"res_<32 hex>"``."""
    return _to_public(RESUME_PREFIX, value)


def from_resume_id(value: str) -> uuid.UUID:
    """``"res_<32 hex>"`` -> ``uuid``; ``ValueError`` on anything else."""
    return _from_public(RESUME_PREFIX, value)


def to_suggestion_id(value: uuid.UUID) -> str:
    """``uuid`` -> ``"sug_<32 hex>"``."""
    return _to_public(SUGGESTION_PREFIX, value)


def from_suggestion_id(value: str) -> uuid.UUID:
    """``"sug_<32 hex>"`` -> ``uuid``; ``ValueError`` on anything else."""
    return _from_public(SUGGESTION_PREFIX, value)


def to_fact_id(value: uuid.UUID) -> str:
    """Facts use the plain UUID string."""
    if not isinstance(value, uuid.UUID):
        raise TypeError("expected a uuid.UUID")
    return str(value)


def from_fact_id(value: str) -> uuid.UUID:
    """``str(uuid)`` -> ``uuid``; ``ValueError`` on anything else (case-insensitive hex)."""
    if not isinstance(value, str):
        raise ValueError("malformed id")
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise ValueError("malformed id") from None
    if str(parsed) != value.lower():
        raise ValueError("malformed id")
    return parsed
