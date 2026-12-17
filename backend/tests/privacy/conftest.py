"""Fixtures for the privacy tests.

Every test gets a throwaway ENCRYPTION_KEY / JWT_SECRET (generated per test, never real).

Tests marked ``db`` run only when DATABASE_URL is set AND NEON_BRANCH is exactly "dev" (from the
environment or the repo-root .env.local); otherwise they are skipped. The labels alone are not
trusted: before any test touches the database, the server is asked which Neon branch it is
(``current_setting('neon.branch_id')``) and that must equal NEON_BRANCH_ID, else every DB test is
skipped. Neither value is ever printed. Each runs inside one outer
transaction that is rolled back at the end, so nothing is left in the dev branch. The session
joins that transaction with savepoints, so code under test may call commit().
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from functools import lru_cache
from typing import Any

import pytest
import yaml
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy import create_engine, pool, text
from sqlalchemy.orm import Session

from app.ai.schemas import _errors_for
from app.config import ENV_FILE, REPO_ROOT, Settings, get_settings
from app.security import ratelimit

APP_CONTRACT = REPO_ROOT / "contracts" / "app-openapi.yaml"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "db: needs the Neon dev branch (DATABASE_URL set and NEON_BRANCH=dev)"
    )


def _env_value(name: str) -> str | None:
    if name in os.environ:
        return os.environ[name].strip() or None
    if ENV_FILE.exists():
        value = dotenv_values(ENV_FILE).get(name)
        return value.strip() if value else None
    return None


def _neon_branch() -> str | None:
    return _env_value("NEON_BRANCH")


def connected_to_dev_branch(engine) -> tuple[bool, str]:
    """Ask the server which Neon branch it is and compare with NEON_BRANCH_ID.

    A stale NEON_BRANCH label next to a production DATABASE_URL fails here. Only the outcome
    is reported; the branch ids and the URL are never printed.
    """
    expected = _env_value("NEON_BRANCH_ID")
    if not expected:
        return False, "NEON_BRANCH_ID is not set: cannot prove DATABASE_URL is the dev branch"
    try:
        with engine.connect() as connection:
            actual = connection.scalar(text("SELECT current_setting('neon.branch_id', true)"))
    except Exception:  # noqa: BLE001 - unreachable database: skip, never echo the URL
        return False, "could not connect to DATABASE_URL"
    if not actual or actual.strip() != expected:
        return False, "DATABASE_URL does not point at the NEON_BRANCH_ID branch: DB tests refused"
    return True, ""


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
def privacy_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fresh, fake secrets for every test; settings cache cleared before and after."""
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))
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
    on_dev, reason = connected_to_dev_branch(engine)
    if not on_dev:
        engine.dispose()
        pytest.skip(reason)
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


# --------------------------------------------------------------------------- contract


@lru_cache
def app_contract() -> dict[str, Any]:
    return yaml.safe_load(APP_CONTRACT.read_text(encoding="utf-8"))


def contract_errors(schema_name: str, value: Any) -> list[str]:
    """Every way ``value`` breaks ``components.schemas.<schema_name>`` of the app contract.

    Uses the backend's own small Draft 2020-12 validator (``jsonschema`` is not a dependency);
    it ignores ``if/then/else`` and ``not``, which the export shapes do not rely on.
    """
    root = app_contract()
    return _errors_for(value, {"$ref": f"#/components/schemas/{schema_name}"}, root, "$")


def assert_verified_at_pairing(fact: dict[str, Any]) -> None:
    """The contract's Fact rule ``verified_at`` set iff ``status`` is verified (an if/then/else
    the validator above does not check)."""
    if fact["status"] == "verified":
        assert isinstance(fact["verified_at"], str) and fact["verified_at"], fact["id"]
    else:
        assert fact["verified_at"] is None, fact["id"]
