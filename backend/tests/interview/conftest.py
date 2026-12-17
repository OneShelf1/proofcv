"""Interview test fixtures.

The DB fixtures and the ``db`` marker gate (DATABASE_URL set and NEON_BRANCH == "dev") are
reused from the security tests: every DB test runs inside one transaction that is rolled back.
Each test also gets throwaway ENCRYPTION_KEY / JWT_SECRET values (``security_env``, autouse).
"""

from tests.security.conftest import (  # noqa: F401 - re-exported pytest hooks and fixtures
    db_engine,
    db_session,
    pytest_collection_modifyitems,
    pytest_configure,
    security_env,
)
