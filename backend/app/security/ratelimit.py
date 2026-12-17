"""Rate limits (openapi.yaml, "Rate limits") and web-login throttling.

API keys:
- ``check(key_id)``: 30 requests per rolling minute per key, in memory (sliding window log).
  A request rejected with 429 is not counted, so a client that backs off is not locked out
  for good; every accepted request counts (401s cannot be tied to a key). The window lives in
  one process: with several workers each has its own (documented limitation).
- ``reserve_daily_resume(session, api_key_id)``: the per-key daily quota (20 per UTC day). Call
  it right before tailoring starts. It counts the attempt atomically in ``resume_quota`` and
  commits, so the attempt still counts if tailoring then fails (422 or 500), as the contract
  says. Concurrent calls cannot go over the limit (one conditional upsert, row-locked).
- ``check_daily_resumes(session, api_key_id)``: read-only pre-check (no attempt recorded).

Web login (``check_login`` / ``record_login_failure`` / ``clear_login_failures``):
5 failed logins per 15 minutes per email hash, and 20 sign-up/login attempts per minute per
client IP. In memory, like ``check``.

All raise ``HTTPException(429)`` whose ``detail`` is the contract ``Error`` body
(``rate_limited`` / ``daily_resume_limit`` with ``retry_after_seconds``) and whose headers
carry ``Retry-After`` in whole seconds (at least 1).
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Hashable
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import ResumeQuota

REQUESTS_PER_MINUTE = 30
WINDOW_SECONDS = 60.0
RESUMES_PER_DAY = 20
LOGIN_FAILURES_PER_EMAIL = 5
LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60.0
AUTH_ATTEMPTS_PER_IP = 20
AUTH_IP_WINDOW_SECONDS = 60.0


def too_many(error: str, message: str, retry_after: float) -> HTTPException:
    seconds = max(1, math.ceil(retry_after))
    return HTTPException(
        status_code=429,
        detail={"error": error, "message": message, "retry_after_seconds": seconds},
        headers={"Retry-After": str(seconds)},
    )


class SlidingWindowLimiter:
    """At most ``limit`` hits per ``window`` seconds per key. Thread-safe."""

    def __init__(
        self,
        limit: int = REQUESTS_PER_MINUTE,
        window: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window
        self.clock = clock
        self._hits: dict[Hashable, deque[float]] = {}
        self._lock = threading.Lock()
        self._calls = 0

    def _window(self, key: Hashable, now: float) -> deque[float]:
        """The key's live hits (caller holds the lock)."""
        cutoff = now - self.window
        self._calls += 1
        if self._calls % 1000 == 0:
            self._sweep(cutoff)
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        return hits

    def hit(self, key: Hashable) -> float | None:
        """Record a hit. Returns None if allowed, else seconds until a slot frees up."""
        now = self.clock()
        with self._lock:
            hits = self._window(key, now)
            if len(hits) >= self.limit:
                return hits[0] + self.window - now
            hits.append(now)
            return None

    def peek(self, key: Hashable) -> float | None:
        """Like :meth:`hit` but records nothing: None if a hit would be allowed."""
        now = self.clock()
        with self._lock:
            hits = self._window(key, now)
            if len(hits) >= self.limit:
                return hits[0] + self.window - now
            return None

    def record(self, key: Hashable) -> None:
        """Record a hit even when over the limit (failure counting)."""
        now = self.clock()
        with self._lock:
            self._window(key, now).append(now)

    def clear(self, key: Hashable) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def _sweep(self, cutoff: float) -> None:
        """Drop keys with no hit inside the window, so memory stays bounded."""
        for key in [k for k, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_limiter = SlidingWindowLimiter()
_login_failures = SlidingWindowLimiter(LOGIN_FAILURES_PER_EMAIL, LOGIN_FAILURE_WINDOW_SECONDS)
_auth_ip = SlidingWindowLimiter(AUTH_ATTEMPTS_PER_IP, AUTH_IP_WINDOW_SECONDS)


def get_limiter() -> SlidingWindowLimiter:
    return _limiter


def reset() -> None:
    """Forget every window (tests)."""
    _limiter.reset()
    _login_failures.reset()
    _auth_ip.reset()


def check(key_id: Hashable, *, limiter: SlidingWindowLimiter | None = None) -> None:
    """Count one request for ``key_id``; raise 429 ``rate_limited`` when over the limit."""
    limiter = limiter or _limiter
    retry_after = limiter.hit(key_id)
    if retry_after is not None:
        raise too_many(
            "rate_limited",
            f"Limit of {limiter.limit} requests per minute reached.",
            retry_after,
        )


# --------------------------------------------------------------------------- web login


def check_ip(client_ip: str | None) -> None:
    """Count one sign-up/login attempt from ``client_ip`` (skipped when unknown)."""
    if not client_ip:
        return
    retry_after = _auth_ip.hit(client_ip)
    if retry_after is not None:
        raise too_many("rate_limited", "Too many sign-in attempts. Try again later.", retry_after)


def check_login(email_hash: str, client_ip: str | None = None) -> None:
    """Before verifying a password: 429 when this IP is over its attempt limit or this email
    has had too many recent failures. Counts the attempt against the IP."""
    check_ip(client_ip)
    retry_after = _login_failures.peek(email_hash)
    if retry_after is not None:
        raise too_many(
            "rate_limited", "Too many failed sign-in attempts. Try again later.", retry_after
        )


def record_login_failure(email_hash: str) -> None:
    _login_failures.record(email_hash)


def clear_login_failures(email_hash: str) -> None:
    _login_failures.clear(email_hash)


# --------------------------------------------------------------------------- daily resumes


def _utc(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


def _seconds_to_midnight(now: datetime) -> float:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return (midnight - now).total_seconds()


def _daily_limit_error(now: datetime, limit: int) -> HTTPException:
    return too_many(
        "daily_resume_limit",
        f"Limit of {limit} new resumes per day reached.",
        _seconds_to_midnight(now),
    )


def resumes_today(session: Session, api_key_id: uuid.UUID, *, now: datetime | None = None) -> int:
    """Attempts this key has used today (UTC), failed ones included."""
    day: date = _utc(now).date()
    return (
        session.scalar(
            select(ResumeQuota.attempts).where(
                ResumeQuota.api_key_id == api_key_id, ResumeQuota.day == day
            )
        )
        or 0
    )


def check_daily_resumes(
    session: Session,
    api_key_id: uuid.UUID,
    *,
    now: datetime | None = None,
    limit: int = RESUMES_PER_DAY,
) -> None:
    """Read-only: raise 429 ``daily_resume_limit`` if today's quota is used up.

    Records nothing; use :func:`reserve_daily_resume` right before tailoring starts.
    """
    now = _utc(now)
    if resumes_today(session, api_key_id, now=now) >= limit:
        raise _daily_limit_error(now, limit)


_RESERVE_SQL = text(
    """
    INSERT INTO resume_quota (api_key_id, day, user_id, attempts)
    SELECT id, :day, user_id, 1 FROM api_keys WHERE id = :key_id
    ON CONFLICT (api_key_id, day)
    DO UPDATE SET attempts = resume_quota.attempts + 1
    WHERE resume_quota.attempts < :limit
    RETURNING attempts
    """
)


def reserve_daily_resume(
    session: Session,
    api_key_id: uuid.UUID,
    *,
    now: datetime | None = None,
    limit: int = RESUMES_PER_DAY,
    commit: bool = True,
) -> int:
    """Count one ``POST /resumes`` attempt for this key today (UTC); return the count so far.

    Raises 429 ``daily_resume_limit`` (recording nothing) when ``limit`` attempts were already
    made today, and LookupError for an unknown key. Atomic: the upsert locks the day's row, so
    concurrent calls cannot go over ``limit``. Commits by default, so the attempt still counts
    when tailoring later fails and the request's work is rolled back.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    now = _utc(now)
    attempts = session.execute(
        _RESERVE_SQL, {"day": now.date(), "key_id": api_key_id, "limit": limit}
    ).scalar()
    if attempts is None:
        exists = session.scalar(text("SELECT 1 FROM api_keys WHERE id = :id"), {"id": api_key_id})
        if exists is None:
            raise LookupError("unknown API key")
        raise _daily_limit_error(now, limit)
    if commit:
        session.commit()
    return int(attempts)
