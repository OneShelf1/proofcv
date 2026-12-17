from fastapi.testclient import TestClient

import app.main as main
from app.config import APP_VERSION


def _explode():
    raise AssertionError("/health must not touch the database")


def test_health_ok_without_database(monkeypatch):
    monkeypatch.setattr(main, "get_engine", _explode)
    client = TestClient(main.app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": APP_VERSION}


def test_health_db_hides_error_details(monkeypatch):
    secret = "postgresql+psycopg://user:hunter2@db.example/neondb"  # noqa: S105 (fake)

    def broken_engine():
        raise RuntimeError(f"could not connect to {secret}")

    monkeypatch.setattr(main, "get_engine", broken_engine)
    client = TestClient(main.app)

    response = client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {"status": "error"}
    assert "hunter2" not in response.text


def test_cors_allows_configured_origin_for_get():
    client = TestClient(main.app)

    response = client.options(
        "/health",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_cors_rejects_post_preflight():
    client = TestClient(main.app)

    response = client.options(
        "/health",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )

    assert response.status_code == 400
