"""Unit and DB tests for app.services (fictional data; DB tests roll back on the dev branch)."""

from __future__ import annotations

import uuid

import pytest

from app.db.models import Fact, FactStatus, FactType, FactVisibility, User
from app.domain import ContactInfo
from app.security.contacts import save_contact
from app.services import facts as fact_svc
from app.services import profile as profile_svc
from app.services import suggestions as sug_svc
from app.services.imports import suggested_answers


def test_unbacked_values_finds_skills_and_numbers_not_in_text_or_evidence():
    fact = {
        "text": "Wrote the reconciliation job",
        "skills": ["Java", "Kafka", "Spring Boot"],
        "metrics": [{"value": 20000, "unit": "refunds"}, {"value": 3, "unit": "banks"}],
    }
    skills, metrics = sug_svc.unbacked_values(fact, "In Java with spring boot, 20,000 a day")
    assert skills == ["Kafka"]
    assert metrics == [3]


def test_term_match_is_whole_word():
    assert not sug_svc._term_in("Go", "I wrote it in Golang")
    assert sug_svc._term_in("go", "Built in Go.")


def test_suggested_answers_keeps_only_valid_contract_fields():
    out = suggested_answers(
        {
            "notice_period_days": 60,
            "current_ctc_lpa": None,
            "expected_ctc_lpa": -4,
            "work_authorization": "Indian citizen",
            "notes": ["for forms only"],
        }
    )
    assert out == {"notice_period_days": 60, "work_authorization": "indian_citizen"}
    assert suggested_answers(None) == {}


def test_fact_out_reads_suggestion_evidence_and_months():
    row = Fact(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        type=FactType.BULLET,
        text="Wrote the job",
        start_date="2023-10-01",
        end_date="2024",
        metrics=[],
        skills=[],
        evidence="accepted from applypilot suggestion on 2026-12-17: I wrote it",
        source_quote="I wrote it",
        status=FactStatus.VERIFIED,
        confidence=None,
        visibility=FactVisibility.RESUME,
    )
    out = fact_svc.fact_out(row)
    assert out["evidence"] == {
        "source": "suggestion",
        "quote": "I wrote it",
        "stated_on": "2026-12-17",
    }
    assert out["start_date"] == "2023-10"
    assert out["end_date"] is None
    assert out["confidence"] == 0.0


def _user(db_session) -> User:
    user = User(email_hash=uuid.uuid4().hex, session_version=0)
    db_session.add(user)
    db_session.flush()
    return user


@pytest.mark.db
def test_profile_redacts_contact_without_contact_read(db_session):
    user = _user(db_session)
    save_contact(
        db_session,
        user.id,
        ContactInfo(name="Ananya Rao", email="ananya.fixture@example.com", phone="+910000000099"),
    )
    fact = fact_svc.create_fact(
        db_session,
        user.id,
        {"type": "project", "text": "Built Krishi Mitra, a crop price app for farmers"},
    )
    fact_svc.verify_fact(db_session, user.id, fact["id"])
    # A fact typed with the candidate's name in it (no contact data pattern) is redacted.
    row = db_session.get(Fact, uuid.UUID(fact["id"]))
    row.text = "Ananya Rao built Krishi Mitra, a crop price app"
    db_session.flush()

    hidden = profile_svc.build_profile(db_session, user.id, include_contact=False)
    assert "contact" not in hidden
    assert "Ananya Rao" not in str(hidden)
    assert hidden["profile_version"] == 1
    assert hidden["projects"][0]["id"] == fact["id"]

    shown = profile_svc.build_profile(db_session, user.id, include_contact=True)
    assert shown["contact"]["email"] == "ananya.fixture@example.com"


@pytest.mark.db
def test_fact_create_rejects_contact_and_stays_unverified(db_session):
    user = _user(db_session)
    with pytest.raises(fact_svc.FactInvalid):
        fact_svc.create_fact(
            db_session, user.id, {"type": "bullet", "text": "call +91 00000 00001"}
        )
    out = fact_svc.create_fact(db_session, user.id, {"type": "skill", "text": "Go"})
    assert out["status"] == "unverified"
    assert out["evidence"]["quote"] == fact_svc.MANUAL_QUOTE


@pytest.mark.db
def test_suggestion_create_refuses_contact_details(db_session):
    user = _user(db_session)
    with pytest.raises(sug_svc.SuggestionInvalid):
        sug_svc.create_pending(
            db_session,
            user.id,
            fact={"type": "bullet", "text": "Reach me at someone.fixture@example.com"},
            reason="",
            from_app="applypilot",
            key_name="k",
        )
