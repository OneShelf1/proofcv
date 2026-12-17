"""Tailoring against the Neon dev branch, inside a rolled-back transaction (marker ``db``).

A fictional candidate (dev4y_rahul) is stored as fact rows; contact details are stored
encrypted with a throwaway key. Nothing is committed to the branch.
"""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.ai.none import NoneProvider
from app.db.models import Fact, FactStatus, FactVisibility, ProfileVersion, Resume, User
from app.domain import ContactInfo
from app.ids import from_resume_id
from app.security.contacts import save_contact
from app.tailor import (
    HonestyFailed,
    ResumeNotFound,
    current_profile_version,
    get_resume,
    list_resumes,
    resume_etag,
    resume_pdf,
    resume_pdf_etag,
    tailor_resume,
)
from app.tailor import service as service_module
from tests.tailor.conftest import JOBPULSE_TEST_URL
from tests.tailor.helpers import FakeProvider, contact, fixture_facts, job_input, stub_jobs

pytestmark = pytest.mark.db

TODAY = date(2026, 12, 17)
SLUG = "dev4y_rahul"
PASTED = (
    "Backend Engineer, payments startup in Bengaluru. 3-6 years. Must have: Java, Spring Boot, "
    "PostgreSQL and REST APIs. Good to have: Kafka, Docker, Kubernetes."
)


def _user(session) -> User:
    user = User(email_hash=secrets.token_hex(32))
    session.add(user)
    session.flush()
    return user


def _store_facts(session, user: User, *, verified: bool = True) -> dict[str, uuid.UUID]:
    """Store the fixture's facts; returns fixture id -> row id."""
    ids: dict[str, uuid.UUID] = {}
    now = datetime.now(UTC)
    for raw in fixture_facts(SLUG):
        is_verified = verified and raw["status"] == "verified"
        row = Fact(
            id=uuid.uuid4(),
            user_id=user.id,
            type=raw["type"],
            text=raw["text"],
            organization=raw["organization"],
            title=raw["title"],
            start_date=raw["start_date"],
            end_date=raw["end_date"],
            metrics=raw["metrics"],
            skills=raw["skills"],
            status=FactStatus.VERIFIED if is_verified else FactStatus.UNVERIFIED,
            visibility=FactVisibility.RESUME,
            verified_at=now if is_verified else None,
        )
        session.add(row)
        ids[raw["id"]] = row.id
    session.flush()
    return ids


@pytest.fixture
def candidate(db_session):
    user = _user(db_session)
    ids = _store_facts(db_session, user)
    save_contact(db_session, user.id, contact(SLUG))
    return user, ids


def _tailor(session, user, **kwargs):
    kwargs.setdefault("job_description", PASTED)
    kwargs.setdefault("audience", "startup")
    kwargs.setdefault("provider", NoneProvider())
    return tailor_resume(session, user.id, today=TODAY, **kwargs)


def test_tailor_stores_an_immutable_resume(db_session, candidate):
    user, ids = candidate
    resume = _tailor(db_session, user)

    assert resume["id"].startswith("res_") and len(resume["id"]) == 36
    row = db_session.get(Resume, from_resume_id(resume["id"]))
    assert row is not None and row.user_id == user.id
    assert resume["profile_version"] >= 1
    assert resume["summary"] is None
    assert resume["honesty_report"]["passed"] is True
    assert resume["page_count"] in (1, 2)
    assert resume["template"] in ("experienced", "gcc", "fresher")
    assert set(resume["keyword_coverage"]) == {"covered", "missing"}
    assert set(row.keyword_coverage) == {"covered", "missing", "score"}
    assert row.pdf_template_version and len(row.pdf_template_version) <= 32
    assert resume["created_at"].endswith("Z")

    ref = resume["job_ref"]
    assert ref["source"] == "pasted" and ref["job_id"] is None
    assert len(ref["description_sha256"]) == 64
    assert "Kubernetes" in resume["keyword_coverage"]["missing"]

    # Only verified facts of this candidate are cited.
    verified_ids = {
        str(i)
        for short, i in ids.items()
        if short in {f["id"] for f in fixture_facts(SLUG) if f["status"] == "verified"}
    }
    for section in resume["sections"]:
        for bullet in section["bullets"]:
            assert set(bullet["fact_ids"]) <= verified_ids

    assert get_resume(db_session, user.id, resume["id"]) == resume
    assert resume_etag(resume) == f'"{resume["id"]}-v1"'
    listed = list_resumes(db_session, user.id)
    assert [item["id"] for item in listed] == [resume["id"]]
    assert set(listed[0]) == {
        "id",
        "profile_version",
        "job_ref",
        "audience",
        "template",
        "page_count",
        "created_at",
    }


def test_a_second_call_creates_a_new_row_and_the_first_never_changes(db_session, candidate):
    user, _ = candidate
    first = _tailor(db_session, user)
    second = _tailor(db_session, user, audience="gcc")
    assert first["id"] != second["id"]
    assert get_resume(db_session, user.id, first["id"]) == first
    count = db_session.scalar(
        select(func.count()).select_from(Resume).where(Resume.user_id == user.id)
    )
    assert count == 2
    assert first["profile_version"] == second["profile_version"]  # profile unchanged
    # No update path exists.
    assert not [n for n in dir(service_module) if n.startswith(("update", "edit", "patch", "set_"))]


def test_profile_version_moves_with_the_verified_fact_set(db_session):
    user = _user(db_session)
    assert current_profile_version(db_session, user.id) == 0
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(ProfileVersion)
            .where(ProfileVersion.user_id == user.id)
        )
        == 0
    )
    ids = _store_facts(db_session, user)
    assert current_profile_version(db_session, user.id) == 1
    assert current_profile_version(db_session, user.id) == 1  # unchanged set: same version
    row = db_session.get(Fact, ids[f"{SLUG}-f97"])
    row.status, row.verified_at = FactStatus.REJECTED, None
    db_session.flush()
    assert current_profile_version(db_session, user.id) == 2
    snapshot = db_session.scalars(
        select(ProfileVersion).where(ProfileVersion.user_id == user.id, ProfileVersion.version == 2)
    ).one()
    assert row.id not in snapshot.fact_ids


def test_new_verified_fact_gives_a_new_profile_version_on_the_next_resume(db_session, candidate):
    user, ids = candidate
    first = _tailor(db_session, user)
    row = db_session.get(Fact, ids[f"{SLUG}-f05"])  # unverified in the fixture set
    row.status, row.verified_at = FactStatus.VERIFIED, datetime.now(UTC)
    db_session.flush()
    second = _tailor(db_session, user)
    assert second["profile_version"] == first["profile_version"] + 1
    assert (
        get_resume(db_session, user.id, first["id"])["profile_version"] == first["profile_version"]
    )


def test_pdf_is_rendered_on_request_and_its_etag_follows_the_contact(db_session, candidate):
    user, _ = candidate
    resume = _tailor(db_session, user)
    pdf, etag = resume_pdf(db_session, user.id, resume["id"], today=TODAY)
    assert pdf.startswith(b"%PDF")
    assert etag == resume_pdf_etag(db_session, user.id, resume["id"])
    assert etag != resume_etag(resume)

    pdf_again, etag_again = resume_pdf(db_session, user.id, resume["id"], today=TODAY)
    assert etag_again == etag  # nothing changed

    old = contact(SLUG)
    save_contact(
        db_session,
        user.id,
        ContactInfo(
            name=old.name, email=old.email, phone="+91 90000 00099", city=old.city, links=old.links
        ),
    )
    _, new_etag = resume_pdf(db_session, user.id, resume["id"], today=TODAY)
    assert new_etag != etag
    assert resume_pdf_etag(db_session, user.id, resume["id"]) == new_etag
    # The resume JSON (and its tag) did not change.
    assert get_resume(db_session, user.id, resume["id"]) == resume


def test_pdf_etag_follows_the_cited_facts_and_the_render_keeps_its_ceiling(db_session, candidate):
    user, ids = candidate
    resume = _tailor(db_session, user, max_pages=2)
    row = db_session.get(Resume, from_resume_id(resume["id"]))
    assert json.loads(row.job_ref)["max_pages"] == 2  # stored for re-renders
    assert "max_pages" not in resume["job_ref"]  # not part of the contract job_ref
    _, etag = resume_pdf(db_session, user.id, resume["id"])  # pinned to created_at

    cited = {i for s in resume["sections"] for b in s["bullets"] for i in b["fact_ids"]}
    uncited = next(db_session.get(Fact, v) for v in ids.values() if str(v) not in cited)
    uncited.text = uncited.text + " (edited)"
    db_session.flush()
    assert resume_pdf_etag(db_session, user.id, resume["id"]) == etag  # not printed

    rows = [db_session.get(Fact, uuid.UUID(i)) for i in cited]
    role = next(r for r in rows if getattr(r.type, "value", r.type) == "role")
    role.organization = (role.organization or "") + " Pvt Ltd"
    db_session.flush()
    _, new_etag = resume_pdf(db_session, user.id, resume["id"])
    assert new_etag != etag  # a cited fact's row changed, so the printed PDF can change
    assert resume_pdf_etag(db_session, user.id, resume["id"]) == new_etag


def test_other_users_and_malformed_ids_are_not_found(db_session, candidate):
    user, _ = candidate
    resume = _tailor(db_session, user)
    stranger = _user(db_session)
    assert get_resume(db_session, stranger.id, resume["id"]) is None
    assert get_resume(db_session, user.id, "res_not-an-id") is None
    assert get_resume(db_session, user.id, "res_" + uuid.uuid4().hex) is None
    with pytest.raises(ResumeNotFound):
        resume_pdf(db_session, stranger.id, resume["id"])
    with pytest.raises(ResumeNotFound):
        resume_pdf_etag(db_session, user.id, "garbage")
    assert list_resumes(db_session, stranger.id) == []


def test_honesty_failure_stores_nothing(db_session):
    user = _user(db_session)
    _store_facts(db_session, user, verified=False)
    with pytest.raises(HonestyFailed) as failed:
        _tailor(db_session, user)
    assert failed.value.report["passed"] is False
    assert (
        db_session.scalar(select(func.count()).select_from(Resume).where(Resume.user_id == user.id))
        == 0
    )


def test_ai_lies_are_dropped_and_the_honest_resume_is_stored(db_session, candidate):
    user, ids = candidate
    honest = "Wrote the bank settlement file parsers for 3 banks"
    lie = "Led the payout reconciliation service on Kubernetes"
    draft = {
        "summary": None,
        "sections": [
            {
                "name": "Experience",
                "bullets": [
                    {"text": honest, "fact_ids": [str(ids[f"{SLUG}-f100"])]},
                    {"text": lie, "fact_ids": [str(ids[f"{SLUG}-f99"])]},
                ],
            }
        ],
        "selected_fact_ids": [],
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
    }
    provider = FakeProvider(draft)
    resume = _tailor(db_session, user, provider=provider)
    texts = [b["text"] for s in resume["sections"] for b in s["bullets"]]
    assert honest in texts and lie not in texts
    assert [d["text"] for d in resume["honesty_report"]["dropped_bullets"]] == [lie]
    assert provider.bound is not None and provider.bound["user_id"] == user.id
    assert provider.bound["contact"] == contact(SLUG)  # bound so the AI layer redacts it


@respx.mock
def test_jobpulse_job_is_recorded_in_job_ref(db_session, candidate):
    user, _ = candidate
    job = stub_jobs()["jp_nordhavn-senior-backend"]
    respx.get(f"{JOBPULSE_TEST_URL}/api/v1/jobs/{job['id']}").mock(
        return_value=httpx.Response(200, json=job)
    )
    resume = tailor_resume(
        db_session,
        user.id,
        job_id=job["id"],
        audience="gcc",
        provider=NoneProvider(),
        today=TODAY,
    )
    ref = resume["job_ref"]
    assert ref["source"] == "jobpulse" and ref["job_id"] == job["id"]
    assert ref["title"] == job["title"] and ref["company_name"] == job["company"]["name"]
    assert [g["skill"] for g in resume["gaps"]] == ["Kubernetes"]
    row = db_session.get(Resume, from_resume_id(resume["id"]))
    assert json.loads(row.job_ref)["job_id"] == job["id"]
    assert resume["template"] == "gcc"


@respx.mock
def test_a_pre_resolved_job_is_not_fetched_again(db_session, candidate):
    """The API checks the job, reserves the daily quota, then tailors: one JobPulse read."""
    user, _ = candidate
    route = respx.get(url__startswith=JOBPULSE_TEST_URL)
    job = job_input("jp_rupeeloom-backend-java")
    resume = tailor_resume(
        db_session,
        user.id,
        job_id=job["job_id"],
        audience="startup",
        provider=NoneProvider(),
        today=TODAY,
        resolved_job=job,
    )
    assert not route.called
    assert resume["job_ref"]["job_id"] == "jp_rupeeloom-backend-java"
