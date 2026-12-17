"""Fixtures for the security tests.

Unit tests get throwaway ENCRYPTION_KEY / JWT_SECRET values (generated per test, never real).

Tests marked ``db`` run only when DATABASE_URL is set AND NEON_BRANCH is exactly "dev" (from the
environment or the repo-root .env.local); otherwise they are skipped. Each runs inside one
outer transaction that is rolled back at the end, so nothing is left in the dev branch. The
session joins that transaction with savepoints, so code under test may call commit().
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy import create_engine, pool
from sqlalchemy.orm import Session

from app.config import ENV_FILE, Settings, get_settings
from app.security import ratelimit


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "db: needs the Neon dev branch (DATABASE_URL set and NEON_BRANCH=dev)"
    )


def _neon_branch() -> str | None:
    if "NEON_BRANCH" in os.environ:
        return os.environ["NEON_BRANCH"].strip()
    if ENV_FILE.exists():
        value = dotenv_values(ENV_FILE).get("NEON_BRANCH")
        return value.strip() if value else None
    return None


def db_tests_enabled() -> tuple[bool, str]:
    try:
        has_url = Settings().database_url is not None
    except Exception:  # noqa: BLE001 - a malformed URL just disables DB tests
        has_url = False
    if not has_url:
        return False, "DATABASE_URL is not set"
    if _neon_branch() != "dev":
        return False, "NEON_BRANCH is not 'dev': DB tests only run against the dev branch"
    return True, ""


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    enabled, reason = db_tests_enabled()
    if enabled:
        return
    skip = pytest.mark.skip(reason=reason)
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def security_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fresh, fake secrets for every test; settings cache cleared before and after."""
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("SESSION_TTL_MINUTES", "30")
    get_settings.cache_clear()
    ratelimit.reset()
    yield
    get_settings.cache_clear()
    ratelimit.reset()


@pytest.fixture(scope="session")
def db_engine():
    enabled, reason = db_tests_enabled()
    if not enabled:
        pytest.skip(reason)
    engine = create_engine(
        Settings().sqlalchemy_url(),
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": 30},
    )
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(db_engine) -> Iterator[Session]:
    connection = db_engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()
