"""Contract tests for every /app operation against the Neon dev branch (rolled back).

Status codes and bodies are validated with jsonschema against the component schemas of
contracts/app-openapi.yaml. JobPulse and the AI provider are fakes. All data is fictional
(fixtures/candidates, example.com addresses, the unassigned +91 0... range).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.db.models import Fact, Source, User
from app.privacy.delete import count_rows
from app.services import suggestions as sug_svc
from tests.web.helpers import FIXTURES, PASSWORD, SpyProvider, assert_error, assert_schema

pytestmark = pytest.mark.db

RAHUL = FIXTURES / "dev4y_rahul"
GROUND = json.loads((RAHUL / "expected" / "ground_truth.json").read_text("utf-8"))
RAHUL_CONTACT = {
    "name": GROUND["contact"]["name"],
    "city": GROUND["contact"]["city"],
    "phone": GROUND["contact"]["phone"],
    "email": GROUND["contact"]["email"],
    "linkedin_url": GROUND["contact"]["linkedin"],
    "github_url": GROUND["contact"]["github"],
    "portfolio_url": None,
}
CONSENT = "2026-12-01"


# --------------------------------------------------------------------------- helpers


def signup(client, *, consent: bool = False) -> dict[str, str]:
    email = f"fixture-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post("/app/auth/signup", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    if consent:
        consent_response = client.post("/app/consent", json={"version": CONSENT}, headers=headers)
        assert consent_response.status_code == 200
    headers["X-Test-Email"] = email
    return headers


def h(headers: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k != "X-Test-Email"}


def user_id(client, headers) -> uuid.UUID:
    return uuid.UUID(client.get("/app/auth/me", headers=h(headers)).json()["id"])


def add_fact(client, headers, **fields: Any) -> dict[str, Any]:
    body = {"type": "bullet", "text": "Helped build the payment status API in Java", **fields}
    response = client.post("/app/facts", json=body, headers=h(headers))
    assert response.status_code == 201, response.text
    return response.json()


def verified_profile(client, headers) -> list[dict[str, Any]]:
    """A small fictional verified profile: a role, two bullets, two skills."""
    facts = [
        add_fact(
            client,
            headers,
            type="role",
            text="Backend Engineer at Rupeeline",
            organization="Rupeeline",
            title="Backend Engineer",
            start_date="2023-10",
        ),
        add_fact(
            client,
            headers,
            text="Worked on the payment status API and the UPI webhook consumer in Java",
            organization="Rupeeline",
            title="Backend Engineer",
            skills=["Java"],
        ),
        add_fact(
            client,
            headers,
            text="Built REST APIs with Spring Boot and PostgreSQL",
            organization="Rupeeline",
            title="Backend Engineer",
            skills=["Spring Boot", "PostgreSQL"],
        ),
        add_fact(client, headers, type="skill", text="Java", skills=["Java"]),
        add_fact(client, headers, type="skill", text="PostgreSQL", skills=["PostgreSQL"]),
    ]
    for fact in facts:
        response = client.post(f"/app/facts/{fact['id']}/verify", headers=h(headers))
        assert response.status_code == 200, response.text
    return facts


# --------------------------------------------------------------------------- auth + consent


def test_signup_login_me_logout(client):
    email = f"fixture-{uuid.uuid4().hex[:12]}@example.com"
    created = client.post("/app/auth/signup", json={"email": email, "password": PASSWORD})
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    assert_schema(created.json(), "Session")
    assert email not in json.dumps(created.json()["user"])

    assert_error(
        client.post("/app/auth/signup", json={"email": email, "password": PASSWORD}),
        409,
        "email_taken",
    )
    assert_error(
        client.post("/app/auth/signup", json={"email": "not-an-email", "password": PASSWORD}),
        422,
        "validation_error",
    )
    bad = client.post("/app/auth/login", json={"email": email, "password": "wrong-password-1"})
    assert_error(bad, 401, "invalid_credentials")
    assert bad.headers["www-authenticate"] == 'Bearer realm="proofcv-app"'

    login = client.post("/app/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200
    assert_schema(login.json(), "Session")
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    me = client.get("/app/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.headers["cache-control"] == "private, no-cache"
    assert_schema(me.json(), "Me")
    assert me.json()["consent"] is None

    assert client.post("/app/auth/logout", headers=headers).status_code == 204
    assert_error(client.get("/app/auth/me", headers=headers), 401, "unauthorized")


def test_consent_and_meta(client):
    headers = signup(client)
    assert_error(
        client.post("/app/consent", json={"version": "1999-01-01"}, headers=h(headers)),
        422,
        "validation_error",
    )
    response = client.post("/app/consent", json={"version": CONSENT}, headers=h(headers))
    assert response.status_code == 200
    assert_schema(response.json(), "Consent")
    me = client.get("/app/auth/me", headers=h(headers)).json()
    assert me["consent_current"] is True

    meta = client.get("/app/meta", headers=h(headers))
    assert meta.status_code == 200
    assert_schema(meta.json(), "AppMeta")
    assert meta.json()["consent_version"] == CONSENT
    assert meta.json()["profile_version"] == 0


def test_every_import_needs_consent(client, db_session):
    headers = signup(client)
    calls = [
        ("/app/imports/resume", {"files": {"file": ("cv.pdf", b"%PDF-1.4", "application/pdf")}}),
        ("/app/imports/linkedin", {"files": {"file": ("x.zip", b"PK\x03\x04", "application/zip")}}),
        ("/app/imports/github", {"json": {"username": "rahulmenon-fixture"}}),
        ("/app/imports/braindump", {"json": {"text": "I built a payments API."}}),
    ]
    uid = user_id(client, headers)
    for path, kwargs in calls:
        body = assert_error(
            client.post(path, headers=h(headers), **kwargs), 428, "consent_required"
        )
        assert body["consent_version"] == CONSENT
    assert db_session.scalar(select(func.count()).where(Source.user_id == uid)) == 0


# --------------------------------------------------------------------------- imports


def test_braindump_sends_no_contact_data_to_ai_and_suggests_answers(client, spy, db_session):
    headers = signup(client, consent=True)
    assert client.put("/app/contact", json=RAHUL_CONTACT, headers=h(headers)).status_code == 200
    text = (RAHUL / "inputs" / "braindump.txt").read_text("utf-8")
    text += (
        f"\n\nreach me at {RAHUL_CONTACT['email']} or {RAHUL_CONTACT['phone']}, "
        f"{RAHUL_CONTACT['linkedin_url']}\nNotice period is 60 days.\n"
    )
    spy.facts = []
    response = client.post("/app/imports/braindump", json={"text": text}, headers=h(headers))
    assert response.status_code == 201, response.text
    body = response.json()
    assert_schema(body, "ImportResult")
    assert body["private_answers_suggested"].get("notice_period_days") == 60

    assert spy.bound and spy.bound[-1]["contact"].name == RAHUL_CONTACT["name"]
    sent = "\n".join(spy.sent)
    assert sent, "the brain dump should reach the (fake) AI"
    for value in ("Rahul Menon", "rahul.menon@example.com", "90000 00012", "rahulmenon-fixture"):
        assert value.lower() not in sent.lower(), "contact data reached the AI request"
    # Private answers are not saved until the candidate confirms them.
    answers = client.get("/app/answers", headers=h(headers)).json()
    assert answers["notice_period_days"] is None


def test_resume_pdf_import_stores_text_never_bytes(client, spy, db_session):
    headers = signup(client, consent=True)
    data = (RAHUL / "inputs" / "old_resume.pdf").read_bytes()
    response = client.post(
        "/app/imports/resume",
        files={"file": ("old_resume.pdf", data, "application/pdf")},
        headers=h(headers),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert_schema(body, "ImportResult")
    source = db_session.get(Source, uuid.UUID(body["source_id"]))
    assert source is not None
    assert not (source.extracted_text or "").startswith("%PDF")
    assert "%PDF" not in (source.extracted_text or "")
    assert source.label == "Resume (PDF)"
    # The extracted contact went to the encrypted record, not into the text or the AI.
    sent = "\n".join(spy.sent).lower()
    assert "rahul.menon@example.com" not in sent
    assert "rahul.menon@example.com" not in (source.extracted_text or "").lower()
    contact = client.get("/app/contact", headers=h(headers))
    assert contact.headers["cache-control"] == "no-store"
    assert_schema(contact.json(), "ContactRecord")


def test_resume_upload_checks(client):
    headers = signup(client, consent=True)
    assert_error(
        client.post(
            "/app/imports/resume",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            headers=h(headers),
        ),
        415,
        "unsupported_media_type",
    )
    body = assert_error(
        client.post("/app/imports/resume", headers=h(headers), data={"x": "1"}),
        422,
        "validation_error",
    )
    assert body["fields"][0]["field"] == "file"
    just_over = b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024)
    assert_error(
        client.post(
            "/app/imports/resume",
            files={"file": ("cv.pdf", just_over, "application/pdf")},
            headers=h(headers),
        ),
        413,
        "file_too_large",
    )
    assert_error(
        client.post(
            "/app/imports/resume",
            files={"file": ("cv.pdf", b"%PDF-1.4 broken", "application/pdf")},
            headers=h(headers),
        ),
        422,
        "invalid_file",
    )


def test_linkedin_import_sources_and_merge(client):
    headers = signup(client, consent=True)
    data = (RAHUL / "inputs" / "linkedin_export.zip").read_bytes()
    first = client.post(
        "/app/imports/linkedin",
        files={"file": ("linkedin_export.zip", data, "application/zip")},
        headers=h(headers),
    )
    assert first.status_code == 201, first.text
    assert_schema(first.json(), "ImportResult")
    assert first.json()["facts"], "the export holds facts"
    assert all(f["status"] == "unverified" for f in first.json()["facts"])

    second = client.post(
        "/app/imports/linkedin",
        files={"file": ("linkedin_export.zip", data, "application/zip")},
        headers=h(headers),
    ).json()
    assert second["facts"] == []
    assert second["merged"] == second["facts_found"] > 0

    sources = client.get("/app/sources", headers=h(headers))
    assert sources.status_code == 200
    assert_schema(sources.json(), "SourceList")
    assert len(sources.json()["data"]) == 2


@respx.mock
def test_github_import_unknown_user(client):
    headers = signup(client, consent=True)
    respx.get(url__regex=r"https://api\.github\.com/users/.*").mock(
        return_value=httpx.Response(404, json={"message": "Not Found"})
    )
    assert_error(
        client.post("/app/imports/github", json={"username": "nobody-fixture"}, headers=h(headers)),
        404,
        "github_user_not_found",
    )
    assert_error(
        client.post("/app/imports/github", json={"username": "-bad-"}, headers=h(headers)),
        422,
        "validation_error",
    )


# --------------------------------------------------------------------------- facts


def test_fact_lifecycle(client):
    headers = signup(client)
    created = client.post(
        "/app/facts",
        json={
            "type": "certification",
            "text": "AWS Certified Developer - Associate",
            "organization": "Amazon Web Services",
            "start_date": "2024-03",
            "skills": ["AWS"],
            "evidence_quote": "Passed the exam in March 2024.",
        },
        headers=h(headers),
    )
    assert created.status_code == 201, created.text
    fact = created.json()
    assert_schema(fact, "Fact")
    assert fact["status"] == "unverified"
    assert fact["evidence"] == {
        "source": "manual",
        "quote": "Passed the exam in March 2024.",
        "stated_on": None,
    }
    fid = fact["id"]

    assert_error(
        client.post(
            "/app/facts",
            json={"type": "bullet", "text": "Mail me at someone.fixture@example.com"},
            headers=h(headers),
        ),
        422,
        "validation_error",
    )
    listed = client.get("/app/facts", headers=h(headers))
    assert listed.status_code == 200
    assert_schema(listed.json(), "FactList")
    assert [f["id"] for f in listed.json()["data"]] == [fid]
    assert client.get("/app/facts?q=aws&type=certification", headers=h(headers)).json()["data"]
    assert_error(client.get("/app/facts?status=bogus", headers=h(headers)), 422, "validation_error")

    patched = client.patch(
        f"/app/facts/{fid}", json={"skills": ["AWS", "Lambda"]}, headers=h(headers)
    )
    assert patched.status_code == 200
    assert_schema(patched.json(), "Fact")
    assert_error(
        client.patch(f"/app/facts/{fid}", json={}, headers=h(headers)), 422, "validation_error"
    )
    assert_error(
        client.patch(f"/app/facts/{fid}", json={"status": "verified"}, headers=h(headers)),
        422,
        "validation_error",
    )

    verified = client.post(f"/app/facts/{fid}/verify", headers=h(headers))
    assert verified.status_code == 200
    assert_schema(verified.json(), "Fact")
    assert verified.json()["status"] == "verified"
    assert client.post(f"/app/facts/{fid}/verify", headers=h(headers)).status_code == 200
    assert client.get("/app/meta", headers=h(headers)).json()["profile_version"] == 1

    assert_error(
        client.post(f"/app/facts/{fid}/restore", headers=h(headers)), 409, "invalid_transition"
    )
    rejected = client.post(f"/app/facts/{fid}/reject", headers=h(headers))
    assert rejected.status_code == 200
    assert_schema(rejected.json(), "Fact")
    assert rejected.json()["verified_at"] is None
    assert client.post(f"/app/facts/{fid}/reject", headers=h(headers)).status_code == 200
    assert_error(
        client.post(f"/app/facts/{fid}/verify", headers=h(headers)), 409, "invalid_transition"
    )
    assert client.get("/app/facts", headers=h(headers)).json()["data"] == []
    restored = client.post(f"/app/facts/{fid}/restore", headers=h(headers))
    assert restored.status_code == 200
    assert restored.json()["status"] == "unverified"

    for bad in ("not-a-uuid", str(uuid.uuid4())):
        assert_error(client.post(f"/app/facts/{bad}/verify", headers=h(headers)), 404, "not_found")
        assert_error(
            client.patch(f"/app/facts/{bad}", json={"text": "x"}, headers=h(headers)),
            404,
            "not_found",
        )


def test_other_accounts_facts_are_404(client):
    owner = signup(client)
    fact = add_fact(client, owner)
    other = signup(client)
    assert_error(client.post(f"/app/facts/{fact['id']}/verify", headers=h(other)), 404, "not_found")


# --------------------------------------------------------------------------- private


def test_contact_and_answers(client):
    headers = signup(client)
    record = client.get("/app/contact", headers=h(headers))
    assert record.status_code == 200
    assert_schema(record.json(), "ContactRecord")
    saved = client.put("/app/contact", json=RAHUL_CONTACT, headers=h(headers))
    assert saved.status_code == 200
    assert saved.headers["cache-control"] == "no-store"
    assert_schema(saved.json(), "ContactRecord")
    assert saved.json()["contact"]["github_url"] == RAHUL_CONTACT["github_url"]
    assert_error(
        client.put(
            "/app/contact", json={**RAHUL_CONTACT, "github_url": "github"}, headers=h(headers)
        ),
        422,
        "validation_error",
    )

    empty = client.get("/app/answers", headers=h(headers))
    assert empty.status_code == 200
    assert_schema(empty.json(), "Answers")
    answers = {
        "notice_period_days": 60,
        "current_ctc_lpa": 14.5,
        "expected_ctc_lpa": 20,
        "preferred_cities": ["Pune"],
        "relocation": True,
        "work_authorization": "indian_citizen",
    }
    put = client.put("/app/answers", json=answers, headers=h(headers))
    assert put.status_code == 200
    assert put.headers["cache-control"] == "no-store"
    assert_schema(put.json(), "Answers")
    assert put.json()["notice_period_days"] == 60
    assert_error(
        client.put("/app/answers", json={**answers, "notice_period_days": 400}, headers=h(headers)),
        422,
        "validation_error",
    )


# --------------------------------------------------------------------------- keys + suggestions


def test_keys(client):
    headers = signup(client)
    created = client.post(
        "/app/keys",
        json={"name": "ApplyPilot on laptop", "scopes": ["profile:read", "resumes:read"]},
        headers=h(headers),
    )
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    assert_schema(created.json(), "ApiKeyCreated")
    key = created.json()
    assert key["key"].startswith("pcv_")
    listed = client.get("/app/keys", headers=h(headers))
    assert listed.status_code == 200
    assert_schema(listed.json(), "ApiKeyList")
    assert key["key"] not in listed.text
    assert_error(
        client.post("/app/keys", json={"name": "x", "scopes": ["root"]}, headers=h(headers)),
        422,
        "validation_error",
    )
    assert client.delete(f"/app/keys/{key['id']}", headers=h(headers)).status_code == 204
    assert client.delete(f"/app/keys/{key['id']}", headers=h(headers)).status_code == 204
    assert client.get("/app/keys", headers=h(headers)).json()["data"][0]["revoked_at"]
    assert_error(client.delete(f"/app/keys/{uuid.uuid4()}", headers=h(headers)), 404, "not_found")
    assert_error(client.delete("/app/keys/nope", headers=h(headers)), 404, "not_found")


def _suggest(db_session, uid, **fact) -> str:
    out = sug_svc.create_pending(
        db_session,
        uid,
        fact={
            "type": "bullet",
            "text": "Wrote the reconciliation job for UPI refunds",
            "organization": "Rupeeline",
            "metrics": [{"value": 20000, "unit": "refunds per day"}],
            "skills": ["Java", "Kafka"],
            **fact,
        },
        reason="Mentioned while answering a cover-letter question.",
        from_app="applypilot",
        key_name="ApplyPilot on laptop",
    )
    db_session.commit()
    return out["id"]


def test_suggestions_accept_checks_skills_server_side(client, db_session):
    headers = signup(client)
    uid = user_id(client, headers)
    sid = _suggest(db_session, uid)
    listed = client.get("/app/suggestions", headers=h(headers))
    assert listed.status_code == 200
    assert_schema(listed.json(), "SuggestionList")
    assert [s["id"] for s in listed.json()["data"]] == [sid]

    # Kafka is in neither the fact text nor the evidence: refused, nothing created.
    body = assert_error(
        client.post(
            f"/app/suggestions/{sid}/accept",
            json={"evidence": "I wrote this job in Java; it matches about 20,000 refunds a day."},
            headers=h(headers),
        ),
        422,
        "validation_error",
    )
    assert body["fields"][0]["field"] == "skills"
    # A number not stated anywhere is refused too.
    assert_error(
        client.post(
            f"/app/suggestions/{sid}/accept",
            json={"evidence": "I wrote this job in Java.", "skills": ["Java"]},
            headers=h(headers),
        ),
        422,
        "validation_error",
    )
    # Adding a skill that was never suggested is refused.
    assert_error(
        client.post(
            f"/app/suggestions/{sid}/accept",
            json={"evidence": "Java and Go", "skills": ["Go"]},
            headers=h(headers),
        ),
        422,
        "validation_error",
    )
    assert client.get("/app/facts", headers=h(headers)).json()["data"] == []

    accepted = client.post(
        f"/app/suggestions/{sid}/accept",
        json={
            "evidence": "I wrote this job in Java; it matches about 20,000 refunds a day.",
            "skills": ["java"],
        },
        headers=h(headers),
    )
    assert accepted.status_code == 200, accepted.text
    assert_schema(accepted.json(), "SuggestionDecision")
    fact = accepted.json()["fact"]
    assert fact["status"] == "verified"
    assert fact["skills"] == ["Java"]
    assert fact["evidence"]["source"] == "suggestion"
    assert_error(
        client.post(f"/app/suggestions/{sid}/accept", json={"evidence": "x"}, headers=h(headers)),
        409,
        "already_decided",
    )

    other = _suggest(db_session, uid, text="Ran the on-call rota")
    rejected = client.post(f"/app/suggestions/{other}/reject", headers=h(headers))
    assert rejected.status_code == 200
    assert_schema(rejected.json(), "SuggestionDecision")
    assert rejected.json()["fact"] is None
    assert_error(
        client.post(f"/app/suggestions/{other}/reject", headers=h(headers)), 409, "already_decided"
    )
    assert_error(
        client.post("/app/suggestions/sug_nope/reject", headers=h(headers)), 404, "not_found"
    )
    done = client.get("/app/suggestions?status=accepted", headers=h(headers)).json()["data"]
    assert [s["id"] for s in done] == [sid]


# --------------------------------------------------------------------------- jobs + resumes


def test_jobs_proxy(client):
    headers = signup(client)
    listed = client.get("/app/jobs", headers=h(headers))
    assert listed.status_code == 200
    assert_schema(listed.json(), "JobList")
    assert all(j["status"] == "open" for j in listed.json()["data"])
    job = client.get("/app/jobs/jp_khetisetu-founding-engineer", headers=h(headers))
    assert job.status_code == 200
    assert_schema(job.json(), "Job")
    assert job.json()["status"] == "closed"
    assert_error(
        client.get("/app/jobs/jp_unknown-fixture", headers=h(headers)), 404, "job_not_found"
    )


def test_resumes(client):
    headers = signup(client)
    verified_profile(client, headers)
    bad = [
        ({"job_id": "jp_khetisetu-founding-engineer", "audience": "startup"}, 409, "job_closed"),
        ({"job_id": "jp_bdgcl-assistant-manager-it", "audience": "government"}, 422, "job_expired"),
        ({"job_id": "jp_nobody-fixture", "audience": "startup"}, 404, "job_not_found"),
        (
            {
                "job_id": "jp_rupeeloom-backend-java",
                "job_description": "x" * 60,
                "audience": "startup",
            },
            422,
            "validation_error",
        ),
        ({"audience": "startup"}, 422, "validation_error"),
    ]
    for body, status, code in bad:
        assert_error(client.post("/app/resumes", json=body, headers=h(headers)), status, code)

    created = client.post(
        "/app/resumes",
        json={"job_id": "jp_rupeeloom-backend-java", "audience": "startup", "max_pages": 1},
        headers=h(headers),
    )
    assert created.status_code == 201, created.text
    resume = created.json()
    assert_schema(resume, "Resume")
    assert created.headers["location"] == f"/app/resumes/{resume['id']}"
    etag = created.headers["etag"]

    got = client.get(f"/app/resumes/{resume['id']}", headers=h(headers))
    assert got.status_code == 200
    assert_schema(got.json(), "Resume")
    assert got.headers["etag"] == etag
    cached = client.get(
        f"/app/resumes/{resume['id']}", headers={**h(headers), "If-None-Match": etag}
    )
    assert cached.status_code == 304

    listed = client.get("/app/resumes", headers=h(headers))
    assert listed.status_code == 200
    assert_schema(listed.json(), "ResumeList")
    assert [r["id"] for r in listed.json()["data"]] == [resume["id"]]

    pdf = client.get(f"/app/resumes/{resume['id']}/pdf", headers=h(headers))
    assert pdf.status_code == 200, pdf.text[:300]
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert pdf.headers["etag"] != etag
    again = client.get(
        f"/app/resumes/{resume['id']}/pdf",
        headers={**h(headers), "If-None-Match": pdf.headers["etag"]},
    )
    assert again.status_code == 304

    for bad_id in ("res_nope", f"res_{uuid.uuid4().hex}"):
        assert_error(client.get(f"/app/resumes/{bad_id}", headers=h(headers)), 404, "not_found")
        assert_error(client.get(f"/app/resumes/{bad_id}/pdf", headers=h(headers)), 404, "not_found")
    other = signup(client)
    assert_error(client.get(f"/app/resumes/{resume['id']}", headers=h(other)), 404, "not_found")


def test_resume_with_no_verified_facts_fails_honestly(client):
    headers = signup(client)
    add_fact(client, headers)  # unverified: never used
    response = client.post(
        "/app/resumes",
        json={
            "job_description": "Backend engineer, Java and PostgreSQL, REST APIs, 2-4 years. " * 2,
            "audience": "mnc",
        },
        headers=h(headers),
    )
    assert response.status_code == 422, response.text
    assert_schema(response.json(), "Error")
    assert response.json()["error"] == "honesty_check_failed"


# --------------------------------------------------------------------------- interview


def _drive_to_proposal(client, headers, session_id, turn):
    answers = iter(
        [
            "I wrote the webhook consumer that takes UPI callbacks from partner banks.",
            "I don't remember the volume.",
            "Payment status updates stopped getting lost.",
            "Nothing more.",
        ]
    )
    for _ in range(8):
        if turn["kind"] != "question":
            return turn
        response = client.post(
            f"/app/interview/sessions/{session_id}/answer",
            json={"text": next(answers)},
            headers=h(headers),
        )
        assert response.status_code == 200, response.text
        turn = response.json()
        assert_schema(turn, "InterviewTurn")
    return turn


def test_interview_flow(client, db_session):
    headers = signup(client)
    facts = verified_profile(client, headers)
    target = facts[1]
    started = client.post(
        "/app/interview/sessions", json={"fact_ids": [target["id"]]}, headers=h(headers)
    )
    assert started.status_code == 201, started.text
    assert_schema(started.json(), "InterviewSession")
    session_id = started.json()["session_id"]
    turn = started.json()["turn"]
    assert turn["kind"] == "question"

    assert_error(
        client.post(
            f"/app/interview/sessions/{session_id}/answer",
            json={"text": "x", "skip": True},
            headers=h(headers),
        ),
        422,
        "validation_error",
    )
    # A private form answer is cut out of the interview and offered for /app/answers instead.
    private = client.post(
        f"/app/interview/sessions/{session_id}/answer",
        json={"text": "I wrote the webhook consumer for UPI callbacks. Notice period is 60 days."},
        headers=h(headers),
    )
    assert private.status_code == 200, private.text
    turn = private.json()
    assert_schema(turn, "InterviewTurn")
    assert turn.get("private_answers_suggested", {}).get("notice_period_days") == 60

    turn = _drive_to_proposal(client, headers, session_id, turn)
    assert turn["kind"] == "proposal", turn
    n = turn["proposals"][0]["n"]
    accepted = client.post(
        f"/app/interview/sessions/{session_id}/proposals/{n}/accept",
        json={"text": "Wrote the webhook consumer that takes UPI callbacks from partner banks"},
        headers=h(headers),
    )
    assert accepted.status_code == 201, accepted.text
    decision = accepted.json()
    assert_schema(decision, "ProposalDecision")
    assert decision["fact"]["status"] == "verified"
    assert decision["proposal"]["status"] == "accepted"
    old = db_session.get(Fact, uuid.UUID(target["id"]))
    db_session.refresh(old)
    assert getattr(old.status, "value", old.status) == "rejected"
    assert_error(
        client.post(
            f"/app/interview/sessions/{session_id}/proposals/{n}/accept", headers=h(headers)
        ),
        409,
        "already_decided",
    )
    assert_error(
        client.post(
            f"/app/interview/sessions/{session_id}/proposals/99/reject", headers=h(headers)
        ),
        404,
        "not_found",
    )
    assert_error(
        client.post(
            f"/app/interview/sessions/{uuid.uuid4()}/answer",
            json={"skip": True},
            headers=h(headers),
        ),
        404,
        "not_found",
    )


def test_interview_reject_proposal_and_finish(client):
    headers = signup(client)
    facts = verified_profile(client, headers)
    started = client.post(
        "/app/interview/sessions", json={"fact_ids": [facts[2]["id"]]}, headers=h(headers)
    ).json()
    turn = _drive_to_proposal(client, headers, started["session_id"], started["turn"])
    if turn["kind"] == "proposal":
        n = turn["proposals"][0]["n"]
        rejected = client.post(
            f"/app/interview/sessions/{started['session_id']}/proposals/{n}/reject",
            headers=h(headers),
        )
        assert rejected.status_code == 200
        assert_schema(rejected.json(), "ProposalDecision")
        assert rejected.json()["fact"] is None
    for _ in range(5):
        response = client.post(
            f"/app/interview/sessions/{started['session_id']}/answer",
            json={"skip": True},
            headers=h(headers),
        )
        if response.status_code == 409:
            assert_error(response, 409, "session_finished")
            break
        assert response.status_code == 200
        assert_schema(response.json(), "InterviewTurn")
    else:
        pytest.fail("the interview never finished")
    assert_error(
        client.post(
            "/app/interview/sessions", json={"fact_ids": [str(uuid.uuid4())]}, headers=h(headers)
        ),
        404,
        "not_found",
    )


# --------------------------------------------------------------------------- account


def test_export_both_formats(client):
    headers = signup(client)
    client.put("/app/contact", json=RAHUL_CONTACT, headers=h(headers))
    verified_profile(client, headers)
    raw = client.get("/app/export?format=raw", headers=h(headers))
    assert raw.status_code == 200
    assert raw.headers["cache-control"] == "no-store"
    assert "attachment" in raw.headers["content-disposition"]
    assert_schema(raw.json(), "RawExport")
    resume = client.get("/app/export?format=json_resume", headers=h(headers))
    assert resume.status_code == 200
    assert_schema(resume.json(), "JsonResume")
    assert_error(client.get("/app/export", headers=h(headers)), 422, "validation_error")


def test_delete_account_leaves_zero_rows(client, db_session):
    headers = signup(client, consent=True)
    uid = user_id(client, headers)
    client.put("/app/contact", json=RAHUL_CONTACT, headers=h(headers))
    verified_profile(client, headers)
    client.post("/app/keys", json={"name": "k", "scopes": ["profile:read"]}, headers=h(headers))
    client.post(
        "/app/imports/braindump", json={"text": "I built a payments API."}, headers=h(headers)
    )

    for wrong in ({}, {"confirm": "delete my data"}, {"confirm": "DELETE MY DATA", "x": 1}):
        assert_error(
            client.request("DELETE", "/app/account", json=wrong, headers=h(headers)),
            422,
            "validation_error",
        )
    assert db_session.get(User, uid) is not None

    response = client.request(
        "DELETE", "/app/account", json={"confirm": "DELETE MY DATA"}, headers=h(headers)
    )
    assert response.status_code == 204
    db_session.expire_all()
    assert db_session.get(User, uid) is None
    assert all(n == 0 for n in count_rows(db_session, uid).values())
    assert_error(client.get("/app/auth/me", headers=h(headers)), 401, "unauthorized")


def test_spy_provider_records_nothing_unbound():
    spy = SpyProvider()
    assert spy.bind(contact=None) is spy
