"""Wave-3 cleanup: error codes per path, Vary contract, contact suggestions, suggestion
backing, the atomic daily limit and the name-only PDF. Fictional data only."""

from __future__ import annotations

import io
import threading
import uuid

import pytest
from pypdf import PdfReader
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.api import v1 as api_v1
from app.db.models import User
from app.domain import ContactInfo
from app.importers import ImportResult
from app.security import apikeys, auth
from app.web import imports as web_imports
from app.web.errors import ApiError, _body_from_detail
from app.web.imports import contact_suggestion
from app.web.keys import metric_backed
from tests.api_v1.helpers import PREFIX, check
from tests.api_v1.test_contract_db import SUGGESTION, _create, key, world  # noqa: F401
from tests.web.helpers import assert_schema
from tests.web.test_contract_db import RAHUL_CONTACT, h, signup

# --------------------------------------------------------------------------- offline


def test_insufficient_scope_is_rewritten_only_on_app():
    detail = {"error": "insufficient_scope", "required": "contact:read"}
    assert _body_from_detail(403, detail, "/app/keys")["error"] == "unauthorized"
    body = _body_from_detail(403, detail, "/api/v1/profile")
    assert body["error"] == "insufficient_scope"
    assert body["required"] == "contact:read"
    assert "contact:read" in body["message"]


def test_metric_must_match_value_and_unit():
    text = "Refunds went from 48 hrs to 6 hrs; cut cost by 40%; a team of 4 engineers."
    assert metric_backed(48, "hours", text)
    assert metric_backed(40, "%", text)
    assert metric_backed(4, "people", text)
    assert not metric_backed(40, "hours", text)  # right number, wrong unit
    assert not metric_backed(10, "people", text)
    assert not metric_backed(6, "days", text)


def test_contact_suggestion_masks_only_new_values():
    stored = ContactInfo(name="Asha Testwala", email="asha@example.com", phone="+910000000001")
    found = ContactInfo(
        name="Asha Testwala",
        email="asha.new@example.com",
        phone="+910000000099",
        links=("https://github.com/asha-fixture",),
    )
    out = contact_suggestion(found, stored)
    assert out == {
        "email": "a***@example.com",
        "phone": "**********99",
        "github_url": "github.com/***",
    }
    assert contact_suggestion(stored, stored) is None
    assert contact_suggestion(None, stored) is None


# --------------------------------------------------------------------------- database


@pytest.mark.db
def test_forbidden_on_api_v1_keeps_insufficient_scope(client, world):  # noqa: F811
    r = client.get(f"{PREFIX}/answers", headers=world["no_private"])
    body = check(r, "get", "/answers")
    assert r.status_code == 403
    assert body["error"] == "insufficient_scope" and body["required"] == "answers:read"
    assert "insufficient_scope" in r.headers["www-authenticate"]


@pytest.mark.db
def test_pdf_without_contact_read_has_name_only(client, world):  # noqa: F811
    rid = _create(client, world["all"]).json()["id"]
    plain = key(client, world["headers"], "resumes:read", name="pdf only")
    r = client.get(f"{PREFIX}/resumes/{rid}/pdf", headers=plain)
    check(r, "get", "/resumes/{id}/pdf")
    assert r.status_code == 200
    text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r.content)).pages)
    flat = text.replace(" ", "").lower()
    assert RAHUL_CONTACT["name"].split()[0].lower() in text.lower()
    assert RAHUL_CONTACT["email"].lower() not in flat
    assert "@" not in text
    digits = "".join(c for c in RAHUL_CONTACT["phone"] if c.isdigit())
    assert digits[-8:] not in "".join(c for c in text if c.isdigit())
    assert "rahulmenon-fixture" not in flat
    assert r.headers["etag"].endswith('-nocontact"')
    # with contact:read the header carries the email; the tags differ
    full = client.get(f"{PREFIX}/resumes/{rid}/pdf", headers=world["all"])
    full_text = "".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(full.content)).pages)
    assert RAHUL_CONTACT["email"].lower() in full_text.replace(" ", "").lower()
    assert full.headers["etag"] != r.headers["etag"]
    again = client.get(
        f"{PREFIX}/resumes/{rid}/pdf", headers={**plain, "If-None-Match": r.headers["etag"]}
    )
    assert again.status_code == 304


@pytest.mark.db
def test_suggestion_cannot_back_itself_with_its_own_text(client, world):  # noqa: F811
    def suggest() -> str:
        r = client.post(f"{PREFIX}/suggestions", json=SUGGESTION, headers=world["all"])
        assert r.status_code == 202, r.text
        return r.json()["id"]

    # "Java" is only in the app's own fact text, not in the candidate's evidence
    r = client.post(
        f"/app/suggestions/{suggest()}/accept",
        json={"evidence": "Yes, I wrote that reconciliation job, about 20,000 refunds a day."},
        headers=h(world["headers"]),
    )
    assert r.status_code == 422 and r.json()["fields"][0]["field"] == "skills", r.text
    # the number is there but with another unit
    r = client.post(
        f"/app/suggestions/{suggest()}/accept",
        json={"evidence": "I wrote it in Java; it ran in 20000 ms."},
        headers=h(world["headers"]),
    )
    assert r.status_code == 422 and r.json()["fields"][0]["field"] == "metrics", r.text
    r = client.post(
        f"/app/suggestions/{suggest()}/accept",
        json={"evidence": "I wrote it in Java; it handles 20,000 refunds per day."},
        headers=h(world["headers"]),
    )
    assert r.status_code == 200, r.text


@pytest.mark.db
def test_import_with_saved_contact_suggests_masked_contact(client, db_session, monkeypatch):
    headers = signup(client, consent=True)
    assert client.put("/app/contact", json=RAHUL_CONTACT, headers=h(headers)).status_code == 200
    new_email = "rahul.fixture.new@example.com"

    def fake_import(text, provider, contact=None):
        return ImportResult(
            kind="braindump",
            label="Brain dump",
            source_text="I built a payments API.",
            facts=[],
            contact=ContactInfo(
                name=RAHUL_CONTACT["name"], email=new_email, phone=RAHUL_CONTACT["phone"]
            ),
        )

    monkeypatch.setattr(web_imports, "import_braindump", fake_import)
    r = client.post("/app/imports/braindump", json={"text": "x"}, headers=h(headers))
    assert r.status_code == 201, r.text
    assert_schema(r.json(), "ImportResult")
    assert r.json()["contact_suggested"] == {"email": "r***@example.com"}
    assert new_email not in r.text
    stored = client.get("/app/contact", headers=h(headers)).json()["contact"]
    assert stored["email"] == RAHUL_CONTACT["email"]  # never overwritten by an import


@pytest.mark.db
def test_daily_limit_is_atomic_under_concurrency(db_engine, monkeypatch):
    """Concurrent POST /resumes reservations for one key never exceed the daily limit."""
    limit, workers = 3, 10
    with Session(db_engine) as setup:
        email = f"fixture-{uuid.uuid4().hex[:10]}@example.com"
        user = auth.signup(setup, email, "Fixture-pass-123")
        _, row = apikeys.create_key(setup, user.id, "ApplyPilot", ["resumes:write"])
        user_id, key_id = user.id, row.id
        setup.commit()
    monkeypatch.setattr(api_v1, "RESUMES_PER_DAY", limit)
    try:
        barrier = threading.Barrier(workers)
        outcomes: list[object] = []
        lock = threading.Lock()

        def attempt() -> None:
            with Session(db_engine) as session:
                barrier.wait(timeout=60)
                try:
                    api_v1._daily_limit(session, key_id)
                    outcome: object = "ok"
                except ApiError as exc:
                    outcome = exc.body["error"]
                with lock:
                    outcomes.append(outcome)

        threads = [threading.Thread(target=attempt) for _ in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        assert outcomes.count("ok") == limit
        assert outcomes.count("daily_resume_limit") == workers - limit
    finally:
        with Session(db_engine) as cleanup:
            cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()
