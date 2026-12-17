import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.security import ALL_SCOPES, ratelimit
from app.security.scopes import missing_scope, normalise_scopes


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_all_scopes():
    assert set(ALL_SCOPES) == {
        "profile:read",
        "contact:read",
        "resumes:read",
        "resumes:write",
        "answers:read",
        "suggestions:write",
    }


def test_sliding_window_allows_30_then_blocks():
    clock = FakeClock()
    limiter = ratelimit.SlidingWindowLimiter(clock=clock)
    for _ in range(30):
        assert limiter.hit("k") is None
        clock.now += 0.5
    retry = limiter.hit("k")
    assert retry is not None and 0 < retry <= 60
    # 30 hits spread over 15s starting at t=1000; now t=1015, the first frees at t=1060.
    assert retry == pytest.approx(45.0)


def test_window_slides_and_rejected_hits_do_not_count():
    clock = FakeClock()
    limiter = ratelimit.SlidingWindowLimiter(limit=3, window=60, clock=clock)
    for _ in range(3):
        assert limiter.hit("k") is None
    for _ in range(10):
        assert limiter.hit("k") is not None
    clock.now += 60.01
    for _ in range(3):
        assert limiter.hit("k") is None
    assert limiter.hit("k") is not None


def test_keys_are_independent():
    limiter = ratelimit.SlidingWindowLimiter(limit=1, clock=FakeClock())
    assert limiter.hit("a") is None
    assert limiter.hit("b") is None
    assert limiter.hit("a") is not None


def test_sweep_drops_idle_keys():
    clock = FakeClock()
    limiter = ratelimit.SlidingWindowLimiter(limit=5, clock=clock)
    for i in range(999):
        limiter.hit(f"key{i}")
    clock.now += 120
    limiter.hit("fresh")  # 1000th call triggers a sweep
    assert set(limiter._hits) == {"fresh"}


def test_check_raises_contract_429():
    key = uuid.uuid4()
    for _ in range(30):
        ratelimit.check(key)
    with pytest.raises(HTTPException) as excinfo:
        ratelimit.check(key)
    exc = excinfo.value
    assert exc.status_code == 429
    assert exc.detail["error"] == "rate_limited"
    seconds = exc.detail["retry_after_seconds"]
    assert isinstance(seconds, int) and 1 <= seconds <= 60
    assert exc.headers["Retry-After"] == str(seconds)
    assert set(exc.detail) == {"error", "message", "retry_after_seconds"}


def test_retry_after_is_at_least_one():
    exc = ratelimit.too_many("rate_limited", "m", 0.0001)
    assert exc.headers["Retry-After"] == "1"


def test_daily_limit_counts_and_retry_after_to_utc_midnight():
    session = MagicMock()
    now = datetime(2026, 12, 17, 15, 30, 0, tzinfo=UTC)
    session.scalar.return_value = 19
    ratelimit.check_daily_resumes(session, uuid.uuid4(), now=now)  # 19 < 20: allowed
    session.scalar.return_value = 20
    with pytest.raises(HTTPException) as excinfo:
        ratelimit.check_daily_resumes(session, uuid.uuid4(), now=now)
    exc = excinfo.value
    assert exc.status_code == 429
    assert exc.detail["error"] == "daily_resume_limit"
    assert exc.detail["retry_after_seconds"] == 8 * 3600 + 30 * 60
    assert exc.headers["Retry-After"] == str(8 * 3600 + 30 * 60)


def test_normalise_scopes():
    assert normalise_scopes(["resumes:read", "profile:read", "profile:read"]) == [
        "profile:read",
        "resumes:read",
    ]
    assert normalise_scopes([]) == []
    with pytest.raises(ValueError):
        normalise_scopes(["admin"])
    with pytest.raises(ValueError):
        normalise_scopes("profile:read")


def test_missing_scope():
    assert missing_scope({"profile:read"}, ("profile:read",)) is None
    assert missing_scope({"profile:read"}, ()) is None
    assert missing_scope({"profile:read"}, ("profile:read", "answers:read")) == "answers:read"
    assert missing_scope(set(), ("resumes:write",)) == "resumes:write"


def test_peek_record_clear():
    clock = FakeClock()
    limiter = ratelimit.SlidingWindowLimiter(limit=2, window=60, clock=clock)
    assert limiter.peek("k") is None
    limiter.record("k")
    limiter.record("k")
    assert limiter.peek("k") == pytest.approx(60.0)
    limiter.record("k")  # failures keep counting even over the limit
    assert len(limiter._hits["k"]) == 3
    limiter.clear("k")
    assert limiter.peek("k") is None


def test_login_throttled_after_five_failures_per_email():
    email_hash = "e" * 64
    for _ in range(ratelimit.LOGIN_FAILURES_PER_EMAIL):
        ratelimit.check_login(email_hash)
        ratelimit.record_login_failure(email_hash)
    with pytest.raises(HTTPException) as excinfo:
        ratelimit.check_login(email_hash)
    exc = excinfo.value
    assert exc.status_code == 429 and exc.detail["error"] == "rate_limited"
    assert 1 <= int(exc.headers["Retry-After"]) <= 15 * 60
    ratelimit.check_login("f" * 64)  # other emails unaffected
    ratelimit.clear_login_failures(email_hash)
    ratelimit.check_login(email_hash)


def test_auth_attempts_limited_per_ip():
    for i in range(ratelimit.AUTH_ATTEMPTS_PER_IP):
        ratelimit.check_login(f"{i:064d}", "192.0.2.10")
    with pytest.raises(HTTPException) as excinfo:
        ratelimit.check_login("a" * 64, "192.0.2.10")
    assert excinfo.value.status_code == 429
    with pytest.raises(HTTPException):
        ratelimit.check_ip("192.0.2.10")  # sign-up shares the IP budget
    ratelimit.check_login("a" * 64, "192.0.2.11")
    ratelimit.check_ip(None)  # unknown IP: not limited


def test_reserve_daily_resume_rejects_bad_limit():
    with pytest.raises(ValueError):
        ratelimit.reserve_daily_resume(MagicMock(), uuid.uuid4(), limit=0)


def test_reserve_daily_resume_429_when_upsert_returns_nothing():
    session = MagicMock()
    session.execute.return_value.scalar.return_value = None
    session.scalar.return_value = 1  # the key exists, so the day is full
    now = datetime(2026, 12, 17, 23, 59, 30, tzinfo=UTC)
    with pytest.raises(HTTPException) as excinfo:
        ratelimit.reserve_daily_resume(session, uuid.uuid4(), now=now)
    assert excinfo.value.detail["error"] == "daily_resume_limit"
    assert excinfo.value.headers["Retry-After"] == "30"
    session.commit.assert_not_called()
    session.scalar.return_value = None
    with pytest.raises(LookupError):
        ratelimit.reserve_daily_resume(session, uuid.uuid4(), now=now)
