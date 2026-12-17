"""Checks that answer before any database query: auth on every route, size limits, errors."""

from __future__ import annotations

import pytest

from tests.web.helpers import assert_error, operations, spec

PUBLIC = {("post", "/app/auth/signup"), ("post", "/app/auth/login")}
DUMMY = {
    "{id}": "00000000-0000-4000-8000-000000000000",
    "{n}": "0",
}


def _url(path: str) -> str:
    for key, value in DUMMY.items():
        path = path.replace(key, value)
    return path


PROTECTED = [(m, p) for m, p, _op in operations() if (m, p) not in PUBLIC]


def test_spec_lists_every_operation_once():
    ids = [op["operationId"] for _m, _p, op in operations()]
    assert len(ids) == len(set(ids)) == 39


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_auth_required_everywhere_but_signup_and_login(offline_client, method, path):
    kwargs = {"json": {}} if method in {"post", "put", "patch", "delete"} else {}
    response = offline_client.request(method.upper(), _url(path), **kwargs)
    assert_error(response, 401, "unauthorized")
    assert response.headers["www-authenticate"] == 'Bearer realm="proofcv-app"'


@pytest.mark.parametrize(("method", "path"), PROTECTED[:5])
def test_garbage_token_is_401(offline_client, method, path):
    kwargs = {"json": {}} if method in {"post", "put", "patch", "delete"} else {}
    response = offline_client.request(
        method.upper(), _url(path), headers={"Authorization": "Bearer not-a-jwt"}, **kwargs
    )
    assert_error(response, 401, "unauthorized")


def test_every_protected_operation_declares_401():
    for method, path, op in operations():
        if (method, path) in PUBLIC:
            assert op.get("security") == []
        else:
            assert "401" in op["responses"], (method, path)


def test_resume_upload_over_5_mb_is_refused_before_reading(offline_client):
    big = b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024 + 200_000)
    response = offline_client.post(
        "/app/imports/resume", files={"file": ("cv.pdf", big, "application/pdf")}
    )
    assert_error(response, 413, "file_too_large")


def test_linkedin_upload_over_10_mb_is_refused(offline_client):
    big = b"PK" + b"0" * (10 * 1024 * 1024 + 200_000)
    response = offline_client.post(
        "/app/imports/linkedin", files={"file": ("export.zip", big, "application/zip")}
    )
    assert_error(response, 413, "file_too_large")


def test_large_json_body_is_refused(offline_client):
    response = offline_client.post("/app/imports/braindump", json={"text": "x" * 400_000})
    assert_error(response, 413, "file_too_large")


def test_chunked_body_over_limit_is_413_not_400(offline_client):
    def chunks():
        for _ in range(400):
            yield b"x" * 1024

    response = offline_client.post(
        "/app/imports/braindump", content=chunks(), headers={"content-type": "application/json"}
    )
    assert_error(response, 413, "file_too_large")


def test_health_cors_stays_get_only_but_app_allows_post(offline_client):
    pre = {"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"}
    assert offline_client.options("/health", headers=pre).status_code == 400
    app_pre = {**pre, "Access-Control-Request-Headers": "content-type"}
    assert offline_client.options("/app/facts", headers=app_pre).status_code == 200


def test_signup_body_errors_use_the_error_shape(offline_client):
    body = assert_error(
        offline_client.post("/app/auth/signup", json={"email": "a@example.com"}),
        422,
        "validation_error",
    )
    assert {"field": "password", "message": "Field required"} in body["fields"]
    assert "a@example.com" not in str(body)


def test_unknown_route_is_a_contract_404(offline_client):
    assert_error(offline_client.get("/app/nope"), 404, "not_found")


def test_unexpected_error_never_echoes_details(offline_client):
    # With no database session the login handler fails inside; the body must stay generic.
    response = offline_client.post(
        "/app/auth/login",
        json={"email": "nobody.fixture@example.com", "password": "correct-horse-battery"},
    )
    body = assert_error(response, 500, "internal_error")
    assert "nobody.fixture" not in response.text
    assert body["message"] == "Something went wrong; try again later."


def test_contract_info_mentions_app_base_path():
    assert all(path.startswith("/app/") for path in spec()["paths"])
