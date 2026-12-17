import pytest
from fastapi.testclient import TestClient

from app.main import DEV_DEFAULT_KEY
from tests.conftest import OTHER_KEY

PROTECTED = ["/api/v1/jobs", "/api/v1/jobs/jp_rupeeloom-backend-java"]


def test_health_needs_no_auth(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.parametrize("path", PROTECTED)
def test_missing_key_is_401(client: TestClient, path: str) -> None:
    resp = client.get(path)
    assert resp.status_code == 401
    assert resp.json() == {"error": "unauthorized"}
    assert resp.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("path", PROTECTED)
@pytest.mark.parametrize(
    "header",
    [
        "Bearer wrong-key",
        "Bearer ",
        "Basic dGVzdC1rZXktMTIzOg==",
        "test-key-123",
        "Bearer test-key-12",
    ],
)
def test_invalid_key_is_401(client: TestClient, path: str, header: str) -> None:
    resp = client.get(path, headers={"Authorization": header})
    assert resp.status_code == 401
    assert resp.json() == {"error": "unauthorized"}


def test_unknown_job_without_key_is_401_not_404(client: TestClient) -> None:
    assert client.get("/api/v1/jobs/jp_does-not-exist").status_code == 401


def test_any_configured_key_works(client: TestClient) -> None:
    resp = client.get("/api/v1/jobs", headers={"Authorization": f"Bearer {OTHER_KEY}"})
    assert resp.status_code == 200


def test_dev_key_refused_outside_dev(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOBPULSE_API_KEYS")
    resp = client.get("/api/v1/jobs", headers={"Authorization": f"Bearer {DEV_DEFAULT_KEY}"})
    assert resp.status_code == 401


def test_dev_key_accepted_in_dev(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOBPULSE_API_KEYS")
    monkeypatch.setenv("JOBPULSE_ENV", "dev")
    resp = client.get("/api/v1/jobs", headers={"Authorization": f"Bearer {DEV_DEFAULT_KEY}"})
    assert resp.status_code == 200


def test_dev_key_not_added_when_keys_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JOBPULSE_ENV", "dev")
    resp = client.get("/api/v1/jobs", headers={"Authorization": f"Bearer {DEV_DEFAULT_KEY}"})
    assert resp.status_code == 401


def test_no_keys_configured_fails_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JOBPULSE_API_KEYS", " , ")
    resp = client.get("/api/v1/jobs", headers={"Authorization": "Bearer "})
    assert resp.status_code == 401
