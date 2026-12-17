"""Fixtures for the tailoring tests.

Unit tests need no database. Tests marked ``db`` reuse the security suite's rollback fixtures
(``db_engine``/``db_session``): they run only when DATABASE_URL is set and NEON_BRANCH is
"dev", inside one outer transaction that is rolled back, so nothing is left in the dev branch.
Secrets here are throwaway values generated per test, never real ones.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet

from app.config import get_settings
from tests.security.conftest import (  # noqa: F401 - pytest fixtures and hooks, used by name
    db_engine,
    db_session,
    pytest_collection_modifyitems,
    pytest_configure,
)

JOBPULSE_TEST_URL = "https://jobpulse.test"
JOBPULSE_TEST_KEY = "test-jobpulse-key"  # noqa: S105 - a fake key for respx-mocked calls


@pytest.fixture(autouse=True)
def tailor_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fake ENCRYPTION_KEY and JobPulse settings; AI off. Settings cache cleared around each."""
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("JOBPULSE_BASE_URL", JOBPULSE_TEST_URL)
    monkeypatch.setenv("JOBPULSE_API_KEY", JOBPULSE_TEST_KEY)
    monkeypatch.setenv("AI_PROVIDER", "none")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
