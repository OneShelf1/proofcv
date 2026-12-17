"""Fixtures for the /api/v1 contract tests: reuse the /app suite's app, fakes and DB rollback."""

from __future__ import annotations

from tests.web.conftest import (  # noqa: F401 - pytest fixtures and hooks, used by name
    client,
    db_engine,
    db_session,
    jobs,
    offline_client,
    pytest_collection_modifyitems,
    pytest_configure,
    security_env,
    spy,
    web_env,
)
