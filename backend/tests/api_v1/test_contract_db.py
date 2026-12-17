"""Contract tests for every /api/v1 operation against the Neon dev branch (rolled back).

Every response is checked against the documented response for its status in openapi.yaml
(jsonschema on the body, required headers). JobPulse and the AI provider are fakes (no
network, never the real Anthropic API). All data is fictional (fixtures/candidates).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.api import v1 as api_v1
from app.db.models import Fact, Suggestion, SuggestionStatus
from app.render import RenderError
from tests.api_v1.helpers import PREFIX, check, operations
from tests.web.test_contract_db import RAHUL_CONTACT, h, signup, user_id, verified_profile

pytestmark = pytest.mark.db

# Distinctive private answers so a scan of every body can find them.
ANSWERS = {
    "notice_period_days": 73,
    "current_ctc_lpa": 17.35,
    "expected_ctc_lpa": 23.85,
    "preferred_cities": ["Kochi"],
    "relocation": True,
    "work_authorization": "indian_citizen",
}
JD = (
    "Backend engineer at a fictional fintech. Java, Spring Boot, PostgreSQL and REST APIs; "
    "2-4 years of experience building payment services."
)
SCOPED = {
    "/profile": "profile:read",
    "/facts": "profile:read",
    "/resumes": "resumes:write",
    "/resumes/{id}": "resumes:read",
    "/resumes/{id}/pdf": "resumes:read",
    "/answers": "answers:read",
    "/suggestions": "suggestions:write",
}
SUGGESTION = {
    "fact": {
        "type": "bullet",
        "text": "Wrote the reconciliation job for UPI refunds in Java",
        "organization": "Rupeeline",
        "metrics": [{"value": 20000, "unit": "refunds per day"}],
        "skills": ["Java"],
    },
    "reason": "Mentioned while answering a cover-letter question.",
    "from_app": "applypilot",
}


def key(client, headers, *scopes: str, name: str = "ApplyPilot on laptop") -> dict[str, str]:
    created = client.post(
        "/app/keys", json={"name": name, "scopes": list(scopes)}, headers=h(headers)
    )
    assert created.status_code == 201, created.text
    return {"Authorization": f"Bearer {created.json()['key']}"}


@pytest.fixture
def world(client, db_session) -> dict[str, Any]:
    """A candidate with contact, answers, a verified profile (one fact quoting a contact
    value, as an importer could store) and keys of every scope."""
    headers = signup(client)
    assert client.put("/app/contact", json=RAHUL_CONTACT, headers=h(headers)).status_code == 200
    assert client.put("/app/answers", json=ANSWERS, headers=h(headers)).status_code == 200
    facts = verified_profile(client, headers)
    row = db_session.get(Fact, uuid.UUID(facts[1]["id"]))
    row.text = row.text + " (code at github.com/rahulmenon-fixture)"
    db_session.commit()
    all_scopes = [
        "profile:read",
        "contact:read",
        "resumes:read",
        "resumes:write",
        "answers:read",
        "suggestions:write",
    ]
    return {
        "headers": headers,
        "uid": user_id(client, headers),
        "facts": facts,
        "all": key(client, headers, *all_scopes, name="all"),
        "no_private": key(
            client,
            headers,
            "profile:read",
            "resumes:read",
            "resumes:write",
            "suggestions:write",
            name="no private",
        ),
        "none": key(client, headers, "contact:read", name="contact only"),
    }


def _create(client, auth, **body) -> Any:
    return client.post(
        f"{PREFIX}/resumes",
        json={"job_description": JD, "audience": "startup", **body},
        headers=auth,
    )


def _contact_values() -> list[str]:
    return [
        RAHUL_CONTACT["name"],
        RAHUL_CONTACT["phone"],
        RAHUL_CONTACT["email"],
        "rahulmenon-fixture",
    ]


# --------------------------------------------------------------------------- full contract


def test_every_operation_and_documented_response(client, world, jobs, monkeypatch):
    covered: set[tuple[str, str, str]] = set()
    allk, none = world["all"], world["none"]

    # profile
    r = client.get(f"{PREFIX}/profile", headers=allk)
    body = check(r, "get", "/profile", covered)
    assert body["contact"]["email"] == RAHUL_CONTACT["email"]
    assert r.headers["cache-control"] == "no-store"
    check(
        client.get(f"{PREFIX}/profile", headers={**allk, "If-None-Match": r.headers["etag"]}),
        "get",
        "/profile",
        covered,
    )
    plain = client.get(f"{PREFIX}/profile", headers=world["no_private"])
    assert "contact" not in check(plain, "get", "/profile")
    assert plain.headers["etag"] != r.headers["etag"]
    assert plain.headers["cache-control"] == "private, no-cache"

    # facts
    facts = check(client.get(f"{PREFIX}/facts", headers=allk), "get", "/facts", covered)
    assert {f["id"] for f in facts["data"]} == {f["id"] for f in world["facts"]}
    only = check(client.get(f"{PREFIX}/facts?type=skill&skill=JAVA", headers=allk), "get", "/facts")
    assert [f["text"] for f in only["data"]] == ["Java"]
    check(client.get(f"{PREFIX}/facts?type=link", headers=allk), "get", "/facts", covered)

    # resumes
    created = _create(client, allk, max_pages=1)
    resume = check(created, "post", "/resumes", covered)
    assert created.headers["location"] == f"{PREFIX}/resumes/{resume['id']}"
    for body, status in [
        ({"job_id": "jp_nobody-fixture"}, "404"),
        ({"job_id": "jp_khetisetu-founding-engineer"}, "409"),
        ({"job_id": "jp_bdgcl-assistant-manager-it"}, "422"),
    ]:
        r = client.post(f"{PREFIX}/resumes", json={**body, "audience": "startup"}, headers=allk)
        check(r, "post", "/resumes", covered)
        assert r.status_code == int(status)
    both = client.post(
        f"{PREFIX}/resumes",
        json={"job_id": "jp_rupeeloom-backend-java", "job_description": JD, "audience": "gcc"},
        headers=allk,
    )
    assert check(both, "post", "/resumes")["error"] == "validation_error"

    def down(job_id, **kw):
        from app.tailor.errors import JobPulseUnavailable

        raise JobPulseUnavailable(job_id)

    monkeypatch.setattr(jobs, "get_job", down)
    r = client.post(
        f"{PREFIX}/resumes",
        json={"job_id": "jp_rupeeloom-backend-java", "audience": "mnc"},
        headers=allk,
    )
    assert check(r, "post", "/resumes", covered)["error"] == "upstream_unavailable"

    def boom(*a, **kw):
        raise RenderError("fictional failure")

    with monkeypatch.context() as m:
        m.setattr(api_v1.tailor, "tailor_resume", boom)
        r = _create(client, allk)
        assert check(r, "post", "/resumes", covered)["error"] == "internal_error"

    rid = resume["id"]
    got = client.get(f"{PREFIX}/resumes/{rid}", headers=allk)
    assert check(got, "get", "/resumes/{id}", covered) == resume
    check(
        client.get(
            f"{PREFIX}/resumes/{rid}", headers={**allk, "If-None-Match": got.headers["etag"]}
        ),
        "get",
        "/resumes/{id}",
        covered,
    )
    for bad in ("res_nope", f"res_{uuid.uuid4().hex}", "x" * 64):
        check(client.get(f"{PREFIX}/resumes/{bad}", headers=allk), "get", "/resumes/{id}", covered)
        check(
            client.get(f"{PREFIX}/resumes/{bad}/pdf", headers=allk),
            "get",
            "/resumes/{id}/pdf",
            covered,
        )
    pdf = client.get(f"{PREFIX}/resumes/{rid}/pdf", headers=allk)
    check(pdf, "get", "/resumes/{id}/pdf", covered)
    assert pdf.headers["etag"] != got.headers["etag"]
    assert pdf.headers["content-disposition"] == f'attachment; filename="resume-{rid}.pdf"'
    check(
        client.get(
            f"{PREFIX}/resumes/{rid}/pdf", headers={**allk, "If-None-Match": pdf.headers["etag"]}
        ),
        "get",
        "/resumes/{id}/pdf",
        covered,
    )
    # a contact change gives the PDF a new tag (no 304 for the old one)
    client.put(
        "/app/contact", json={**RAHUL_CONTACT, "city": "Thrissur"}, headers=h(world["headers"])
    )
    fresh = client.get(
        f"{PREFIX}/resumes/{rid}/pdf", headers={**allk, "If-None-Match": pdf.headers["etag"]}
    )
    assert fresh.status_code == 200

    # answers
    answers = check(client.get(f"{PREFIX}/answers", headers=allk), "get", "/answers", covered)
    assert answers["notice_period_days"] == 73

    # suggestions
    sug = check(
        client.post(f"{PREFIX}/suggestions", json=SUGGESTION, headers=allk),
        "post",
        "/suggestions",
        covered,
    )
    assert sug["status"] == "pending" and sug["key_name"] == "all"
    bad = client.post(
        f"{PREFIX}/suggestions", json={**SUGGESTION, "from_app": "Apply Pilot!"}, headers=allk
    )
    check(bad, "post", "/suggestions", covered)
    leak = client.post(
        f"{PREFIX}/suggestions",
        json={**SUGGESTION, "fact": {"type": "bullet", "text": f"Mail {RAHUL_CONTACT['email']}"}},
        headers=allk,
    )
    assert check(leak, "post", "/suggestions")["error"] == "validation_error"

    # meta
    meta = check(client.get(f"{PREFIX}/meta", headers=none), "get", "/meta", covered)
    assert meta["profile_version"] >= 1

    # auth errors for every operation
    bogus = {"Authorization": "Bearer pcv_live_" + "x" * 43}
    for method, path, _ in operations():
        url = PREFIX + path.replace("{id}", rid)
        r = client.request(method.upper(), url, headers=bogus, json={})
        assert check(r, method, path, covered)["error"] == "unauthorized"
        if path in SCOPED:
            r = client.request(method.upper(), url, headers=none, json={})
            body = check(r, method, path, covered)
            assert body == {**body, "error": "insufficient_scope", "required": SCOPED[path]}
            assert f'scope="{SCOPED[path]}"' in r.headers["www-authenticate"]

    # 429 for every operation (fresh key per operation; rate limiter is in memory)
    for method, path, _ in operations():
        k = key(client, world["headers"], *dict.fromkeys(SCOPED.values()), name=f"burst {path}")
        url = PREFIX + path.replace("{id}", rid)
        for _ in range(30):
            client.request(method.upper(), url, headers=k, json={})
        r = client.request(method.upper(), url, headers=k, json={})
        assert check(r, method, path, covered)["error"] == "rate_limited"

    documented = {(m, p, s) for m, p, op in operations() for s in op["responses"]}
    missing = (
        documented
        - covered
        - {(m, p, "500") for m, p, _ in operations() if p != "/resumes"}
        - {("post", "/resumes", "422"), ("post", "/resumes", "429")}
    )
    assert not missing, sorted(missing)


def test_honesty_failure_is_422_with_report(client, world):
    other = signup(client)
    k = key(client, other, "resumes:write")
    r = _create(client, k)
    body = check(r, "post", "/resumes")
    assert body["error"] == "honesty_check_failed"
    assert body["honesty_report"]["passed"] is False


def test_daily_resume_limit(client, world, monkeypatch):
    monkeypatch.setattr(api_v1, "RESUMES_PER_DAY", 1)
    k = key(client, world["headers"], "resumes:write")
    assert _create(client, k).status_code == 201
    r = _create(client, k)
    body = check(r, "post", "/resumes")
    assert body["error"] == "daily_resume_limit"
    assert int(r.headers["retry-after"]) >= 1
    # another key of the same candidate has its own quota
    assert _create(client, key(client, world["headers"], "resumes:write")).status_code == 201


# --------------------------------------------------------------------------- privacy scans


def _every_body(client, auth, rid: str) -> list[str]:
    out = []
    for method, path, _ in operations():
        url = PREFIX + path.replace("{id}", rid)
        if path == "/resumes":
            r = _create(client, auth)
        elif path == "/suggestions":
            r = client.post(url, json=SUGGESTION, headers=auth)
        else:
            r = client.request(method.upper(), url, headers=auth)
        if r.headers.get("content-type", "").startswith("application/json"):
            out.append(r.text)
    for q in ("?type=bullet", "?skill=Java"):
        out.append(client.get(f"{PREFIX}/facts{q}", headers=auth).text)
    return out


def test_key_without_answers_read_never_sees_ctc_or_notice(client, world):
    rid = _create(client, world["all"]).json()["id"]
    for text in _every_body(client, world["no_private"], rid):
        for needle in ("17.35", "23.85", "notice_period", "ctc"):
            assert needle not in text.lower(), needle


def test_key_without_contact_read_never_sees_contact_values(client, world):
    rid = _create(client, world["all"]).json()["id"]
    bodies = _every_body(client, world["no_private"], rid)
    assert any("[redacted]" in b for b in bodies)  # the planted fact was redacted
    for text in bodies:
        for value in _contact_values():
            assert value.lower() not in text.lower(), value
    # with contact:read the profile carries contact; /facts never does
    assert RAHUL_CONTACT["email"] in client.get(f"{PREFIX}/profile", headers=world["all"]).text
    assert RAHUL_CONTACT["email"] not in client.get(f"{PREFIX}/facts", headers=world["all"]).text


def test_resumes_are_immutable(client, world):
    created = _create(client, world["all"])
    rid = created.json()["id"]
    first = client.get(f"{PREFIX}/resumes/{rid}", headers=world["all"])
    # change the profile: the stored resume must not change
    client.post(f"/app/facts/{world['facts'][2]['id']}/reject", headers=h(world["headers"]))
    second = client.get(f"{PREFIX}/resumes/{rid}", headers=world["all"])
    assert first.json() == second.json() == created.json()
    assert first.headers["etag"] == second.headers["etag"] == created.headers["etag"]
    assert _create(client, world["all"]).json()["id"] != rid


def test_suggestions_stay_pending_until_the_candidate_accepts(client, world, db_session):
    before = client.get(f"{PREFIX}/facts", headers=world["all"]).json()["data"]
    sug = client.post(f"{PREFIX}/suggestions", json=SUGGESTION, headers=world["all"]).json()
    assert sug["status"] == "pending"
    assert client.get(f"{PREFIX}/facts", headers=world["all"]).json()["data"] == before
    rows = db_session.scalars(select(Suggestion).where(Suggestion.user_id == world["uid"])).all()
    assert [r.status for r in rows] == [SuggestionStatus.PENDING]
    accepted = client.post(
        f"/app/suggestions/{sug['id']}/accept",
        json={"evidence": "I wrote it in Java; it matches about 20,000 refunds a day."},
        headers=h(world["headers"]),
    )
    assert accepted.status_code == 200, accepted.text
    after = client.get(f"{PREFIX}/facts", headers=world["all"]).json()["data"]
    assert len(after) == len(before) + 1
    assert json.dumps(after).count("reconciliation job") == 1


def test_revoked_key_is_401(client, world):
    created = client.post(
        "/app/keys", json={"name": "tmp", "scopes": ["profile:read"]}, headers=h(world["headers"])
    ).json()
    auth = {"Authorization": f"Bearer {created['key']}"}
    assert client.get(f"{PREFIX}/meta", headers=auth).status_code == 200
    client.delete(f"/app/keys/{created['id']}", headers=h(world["headers"]))
    r = client.get(f"{PREFIX}/meta", headers=auth)
    assert check(r, "get", "/meta")["error"] == "unauthorized"


def test_other_candidates_resume_is_404(client, world):
    rid = _create(client, world["all"]).json()["id"]
    other = signup(client)
    k = key(client, other, "resumes:read")
    check(client.get(f"{PREFIX}/resumes/{rid}", headers=k), "get", "/resumes/{id}")
    assert client.get(f"{PREFIX}/resumes/{rid}/pdf", headers=k).status_code == 404
