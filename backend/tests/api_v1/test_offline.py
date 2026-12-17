"""/api/v1 checks that answer before any database query."""

from __future__ import annotations

import pytest

from tests.api_v1.helpers import PREFIX, check, operations

SAMPLE = {"{id}": "res_0123"}


def _url(path: str) -> str:
    for k, v in SAMPLE.items():
        path = path.replace(k, v)
    return PREFIX + path


def test_spec_has_the_eight_operations():
    ids = sorted(op["operationId"] for _, _, op in operations())
    assert ids == sorted(
        [
            "getProfile",
            "listFacts",
            "createResume",
            "getResume",
            "getResumePdf",
            "getAnswers",
            "createSuggestion",
            "getMeta",
        ]
    )


@pytest.mark.parametrize(("method", "path"), [(m, p) for m, p, _ in operations()])
@pytest.mark.parametrize("auth", [None, "Basic abc", "Bearer ", "Bearer"])
def test_no_or_malformed_key_is_401(offline_client, method, path, auth):
    headers = {"Authorization": auth} if auth is not None else {}
    response = offline_client.request(method.upper(), _url(path), headers=headers, json={})
    body = check(response, method, path)
    assert body["error"] == "unauthorized"
    assert response.headers["www-authenticate"].startswith('Bearer realm="proofcv"')


def test_every_route_is_registered(offline_client):
    routes = set(offline_client.app.openapi()["paths"])
    for _, path, _ in operations():
        assert PREFIX + path.replace("{id}", "{resume_id}") in routes
