"""require_scopes / current_user wired into a throwaway FastAPI app, without a database.

The key lookup is replaced by a fake; the session dependency by a stub. The real lookup is
covered by the db tests.
"""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.db.session import get_session
from app.security import auth, deps

GOOD_KEY = "pcv_live_" + "a" * 43
USER_ID = uuid.uuid4()


class StubSession:
    def __init__(self, users=None):
        self.commits = 0
        self.flushes = 0
        self.users = users or {}

    def commit(self):
        self.commits += 1

    def flush(self):
        self.flushes += 1

    def get(self, _model, ident):
        return self.users.get(ident)


def make_app(session: StubSession, scopes: list[str]) -> FastAPI:
    app = FastAPI()

    # What the API module is expected to do: return an Error-shaped detail as the body.
    @app.exception_handler(HTTPException)
    async def handler(_request, exc: HTTPException):
        body = exc.detail if isinstance(exc.detail, dict) else {"error": "internal_error"}
        return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)

    @app.get("/meta")
    def meta(p: deps.ApiPrincipal = Depends(deps.require_scopes())):
        return {"user": str(p.user_id), "contact": p.has("contact:read")}

    @app.get("/answers")
    def answers(p: deps.ApiPrincipal = Depends(deps.require_scopes("answers:read"))):
        return {"ok": True}

    @app.get("/me")
    def me(user=Depends(deps.current_user)):
        return {"id": str(user.id)}

    row = SimpleNamespace(
        id=uuid.UUID(int=7), user_id=USER_ID, name="ApplyPilot", scopes=scopes, last_used_at=None
    )

    def fake_verify(_session, token, **_kw):
        if token != GOOD_KEY:
            return None
        return row

    app.dependency_overrides[get_session] = lambda: session
    app.state.fake_verify = fake_verify
    return app


@pytest.fixture
def client_for(monkeypatch):
    def build(scopes, session=None):
        session = session or StubSession()
        app = make_app(session, scopes)
        monkeypatch.setattr(deps, "verify_key", app.state.fake_verify)
        return TestClient(app), session

    return build


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer pcv_live_wrong"},
        {"Authorization": GOOD_KEY},
    ],
)
def test_missing_or_bad_key_is_401_with_challenge(client_for, headers):
    client, _ = client_for(["answers:read"])
    response = client.get("/answers", headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == 'Bearer realm="proofcv"'
    assert response.json()["error"] == "unauthorized"
    assert "required" not in response.json()


def test_missing_scope_is_403_with_required(client_for):
    client, _ = client_for(["profile:read"])
    response = client.get("/answers", headers={"Authorization": f"Bearer {GOOD_KEY}"})
    assert response.status_code == 403
    assert response.json() == {"error": "insufficient_scope", "required": "answers:read"}
    assert 'scope="answers:read"' in response.headers["WWW-Authenticate"]


def test_granted_scope_passes_and_commits_last_used(client_for):
    client, session = client_for(["answers:read"])
    response = client.get("/answers", headers={"Authorization": f"Bearer {GOOD_KEY}"})
    assert response.status_code == 200
    assert session.commits == 1


def test_last_used_is_written_at_most_once_a_minute(client_for):
    client, session = client_for(["answers:read"])
    headers = {"Authorization": f"Bearer {GOOD_KEY}"}
    for _ in range(5):
        assert client.get("/answers", headers=headers).status_code == 200
    assert session.commits == 1 and session.flushes == 1


def test_rate_limited_requests_do_no_db_write(client_for):
    client, session = client_for(["answers:read"])
    headers = {"Authorization": f"Bearer {GOOD_KEY}"}
    for _ in range(30):
        client.get("/answers", headers=headers)
    commits = session.commits
    for _ in range(5):
        assert client.get("/answers", headers=headers).status_code == 429
    assert session.commits == commits


def test_first_missing_scope_is_reported(client_for):
    client, _ = client_for(["profile:read"])
    app = client.app

    @app.get("/multi")
    def multi(
        p: deps.ApiPrincipal = Depends(
            deps.require_scopes("profile:read", "contact:read", "answers:read")
        ),
    ):
        return {"ok": True}

    response = client.get("/multi", headers={"Authorization": f"Bearer {GOOD_KEY}"})
    assert response.status_code == 403
    assert response.json() == {"error": "insufficient_scope", "required": "contact:read"}


def test_any_valid_key_reaches_meta(client_for):
    client, _ = client_for([])
    response = client.get("/meta", headers={"Authorization": f"bearer {GOOD_KEY}"})
    assert response.status_code == 200
    assert response.json() == {"user": str(USER_ID), "contact": False}


def test_rate_limit_applies_per_key_including_403s(client_for):
    client, _ = client_for(["profile:read"])
    headers = {"Authorization": f"Bearer {GOOD_KEY}"}
    for _ in range(15):
        assert client.get("/answers", headers=headers).status_code == 403
    for _ in range(15):
        assert client.get("/meta", headers=headers).status_code == 200
    response = client.get("/meta", headers=headers)
    assert response.status_code == 429
    assert response.json()["error"] == "rate_limited"
    assert int(response.headers["Retry-After"]) >= 1


def test_require_scopes_rejects_unknown_scope_at_definition():
    with pytest.raises(ValueError):
        deps.require_scopes("admin:all")


def test_current_user_accepts_valid_session_token(client_for):
    user = SimpleNamespace(id=USER_ID, session_version=0)
    client, _ = client_for([], session=StubSession(users={USER_ID: user}))
    token = auth.issue_token(USER_ID)
    response = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == {"id": str(USER_ID)}


@pytest.mark.parametrize("token", [None, "garbage", "pcv_live_" + "a" * 43])
def test_current_user_rejects_bad_tokens(client_for, token):
    client, _ = client_for([])
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = client.get("/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == 'Bearer realm="proofcv"'


def test_current_user_rejects_revoked_session(client_for):
    user = SimpleNamespace(id=USER_ID, session_version=1)
    client, _ = client_for([], session=StubSession(users={USER_ID: user}))
    old = auth.issue_token(USER_ID, session_version=0)
    new = auth.issue_token(USER_ID, session_version=1)
    assert client.get("/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert client.get("/me", headers={"Authorization": f"Bearer {new}"}).status_code == 200


def test_current_user_rejects_token_of_deleted_user(client_for):
    client, _ = client_for([], session=StubSession(users={}))
    token = auth.issue_token(USER_ID)
    response = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
