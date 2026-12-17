import pytest
from fastapi.testclient import TestClient

from app.main import app

TEST_KEY = "test-key-123"
OTHER_KEY = "second-key-456"


@pytest.fixture(autouse=True)
def _keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBPULSE_API_KEYS", f"{TEST_KEY}, {OTHER_KEY}")
    monkeypatch.delenv("JOBPULSE_ENV", raising=False)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_KEY}"}
