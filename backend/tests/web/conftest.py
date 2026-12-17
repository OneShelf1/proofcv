"""Fixtures for the /app contract tests.

Secrets are throwaway values generated per test (from the security suite's autouse fixture).
DB tests (marker ``db``) run only against the Neon dev branch, inside one outer transaction that
is rolled back, so nothing is left behind. JobPulse and the AI provider are fakes: no network,
never the real Anthropic API. Data is fictional.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.session import get_session
from app.main import create_app
from app.web.deps import get_ai_provider, get_github_client, get_jobs_client
from tests.security.conftest import (  # noqa: F401 - pytest fixtures and hooks, used by name
    db_engine,
    db_session,
    pytest_collection_modifyitems,
    pytest_configure,
    security_env,
)
from tests.web.helpers import FakeJobs, SpyProvider


@pytest.fixture(autouse=True)
def web_env(monkeypatch: pytest.MonkeyPatch, security_env) -> Iterator[None]:  # noqa: F811
    monkeypatch.setenv("AI_PROVIDER", "none")
    monkeypatch.setenv("JOBPULSE_BASE_URL", "https://jobpulse.test")
    monkeypatch.setenv("JOBPULSE_API_KEY", "test-jobpulse-key")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def spy() -> SpyProvider:
    return SpyProvider()


@pytest.fixture
def jobs() -> FakeJobs:
    return FakeJobs()


def _app(session_factory, spy, jobs):
    app = create_app()
    app.dependency_overrides[get_session] = session_factory
    app.dependency_overrides[get_ai_provider] = lambda: spy
    app.dependency_overrides[get_jobs_client] = lambda: jobs
    app.dependency_overrides[get_github_client] = lambda: None
    return app


@pytest.fixture
def offline_client(spy, jobs) -> Iterator[TestClient]:
    """No database: for checks that answer before any query (401, 413, 422 on bodies)."""

    def no_db():
        yield None

    with TestClient(_app(no_db, spy, jobs), raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def client(db_session, spy, jobs) -> Iterator[TestClient]:  # noqa: F811
    def same_session():
        yield db_session

    with TestClient(_app(same_session, spy, jobs), raise_server_exceptions=False) as client:
        yield client
