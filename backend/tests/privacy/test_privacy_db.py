"""Export and delete against the Neon dev branch. Each test runs in a rolled-back transaction.

All data is fictional (fixture-style names, +91 0... phones, example.com links).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy.orm import Session

from app.db.models import (
    AIRequest,
    Audience,
    Fact,
    FactStatus,
    FactType,
    FactVisibility,
    InterviewSession,
    ProfileVersion,
    Resume,
    ResumeQuota,
    Source,
    SourceKind,
    Suggestion,
    User,
)
from app.domain import ContactInfo
from app.privacy.delete import DeletionIncomplete, UserNotFound, count_rows, delete_everything
from app.privacy.export import (
    CONTRACT_RAW_KEYS,
    EXTRA_RAW_KEYS,
    JSON_RESUME_SECTIONS,
    contract_raw_export,
    export_column_key,
    export_json_resume,
    export_raw,
)
from app.privacy.notice import PRIVACY_FIELDS, USER_TABLES
from app.security import answers, apikeys, auth, contacts
from tests.privacy.conftest import assert_verified_at_pairing, contract_errors

pytestmark = pytest.mark.db

PASSWORD = "fictional-pass-123"  # noqa: S105 - test-only, fictional
CONSENT_VERSION = "2026-12-01"
CONTACT = ContactInfo(
    name="Meera Iyer",
    email="meera.iyer.fixture@example.com",
    phone="+910000000077",
    city="Hyderabad",
    links=(
        "https://www.linkedin.com/in/meera-iyer-fixture",
        "https://github.com/meera-iyer-fixture",
    ),
)
ANSWERS = {
    "notice_period_days": 60,
    "current_ctc_lpa": 42.5,
    "expected_ctc_lpa": 55.0,
    "preferred_cities": ["Hyderabad", "Bengaluru"],
    "relocation": True,
    "work_authorization": "indian_citizen",
}


def _verified(**fields) -> dict:
    return {"status": FactStatus.VERIFIED, "verified_at": datetime.now(UTC), **fields}


def make_full_user(session: Session, email: str | None = None) -> dict:
    """A user with at least one row in every user-owned table."""
    email = email or f"privacy-{uuid.uuid4().hex[:10]}@example.com"
    user = auth.signup(session, email, PASSWORD, consent_version=CONSENT_VERSION)
    contacts.save_contact(session, user.id, CONTACT)
    answers.save_answers(session, user.id, ANSWERS)

    source = Source(
        user_id=user.id,
        kind=SourceKind.PDF,
        label="old_resume.pdf",
        extracted_text="Engineering Manager, Halcyon Ridge Technology Centre, 06/2021 - present",
    )
    session.add(source)
    session.flush()

    role = Fact(
        user_id=user.id,
        type=FactType.ROLE,
        text="Engineering Manager, Halcyon Ridge Technology Centre, 06/2021 - present",
        organization="Halcyon Ridge Technology Centre",
        title="Engineering Manager",
        start_date="2021-06",
        source_id=source.id,
        source_quote="Engineering Manager, Halcyon Ridge Technology Centre",
        evidence="resume_pdf: Engineering Manager, Halcyon Ridge Technology Centre",
        confidence=0.95,
        **_verified(),
    )
    bullet = Fact(
        user_id=user.id,
        type=FactType.BULLET,
        text="Her team moved 23 nightly batch jobs from Autosys to AWS Step Functions",
        organization="Halcyon Ridge Technology Centre",
        title="Engineering Manager",
        metrics=[{"value": 23, "unit": "batch jobs"}],
        skills=["AWS Step Functions"],
        source_id=source.id,
        source_quote="moved 23 nightly batch jobs",
        evidence="resume_pdf: moved 23 nightly batch jobs",
        confidence=0.9,
        **_verified(),
    )
    skill = Fact(
        user_id=user.id,
        type=FactType.SKILL,
        text="Java",
        skills=["Java"],
        confidence=1.0,
        evidence="stated in interview on 2026-12-15",
        **_verified(),
    )
    education = Fact(
        user_id=user.id,
        type=FactType.EDUCATION,
        text="B.E. (Computer Science & Engg.), Adyar Valley College of Engineering, 8.1 CGPA",
        organization="Adyar Valley College of Engineering",
        title="B.E. (Computer Science & Engg.)",
        metrics=[{"value": 8.1, "unit": "CGPA"}],
        confidence=0.9,
        **_verified(),
    )
    unverified = Fact(
        user_id=user.id,
        type=FactType.BULLET,
        text="Led a 40-person platform org",
        organization="Halcyon Ridge Technology Centre",
        confidence=0.4,
    )
    private = Fact(
        user_id=user.id,
        type=FactType.AWARD,
        text="Biodata-only award for a PSU form",
        visibility=FactVisibility.PRIVATE,
        confidence=1.0,
        **_verified(),
    )
    link = Fact(
        user_id=user.id,
        type=FactType.LINK,
        text="https://github.com/meera-iyer-fixture",
        source_id=source.id,
        confidence=1.0,
        **_verified(),
    )
    facts = [role, bullet, skill, education, unverified, private, link]
    session.add_all(facts)
    session.flush()

    version = ProfileVersion(
        user_id=user.id, version=1, fact_ids=[role.id, bullet.id, skill.id, education.id]
    )
    session.add(version)
    plaintext_key, key = apikeys.create_key(
        session, user.id, "ApplyPilot", ["profile:read", "resumes:write"]
    )
    session.flush()

    resume = Resume(
        user_id=user.id,
        profile_version=1,
        job_ref=json.dumps(
            {
                "source": "pasted",
                "job_id": None,
                "title": "Engineering Manager",
                "company_name": "Nimbus GCC",
                "description_sha256": hashlib.sha256(b"fictional job").hexdigest(),
            }
        ),
        audience=Audience.GCC,
        template="experienced",
        sections=[
            {
                "heading": "Experience",
                "bullets": [{"text": bullet.text, "fact_ids": [str(bullet.id)]}],
            }
        ],
        summary=None,
        honesty_report={
            "passed": True,
            "dropped_bullets": [],
            "code_checks": [],
            "judge": [],
            "checked_at": "2026-12-17T10:30:00Z",
        },
        keyword_coverage={"covered": ["Java"], "missing": [], "score": 1.0},
        gaps=[],
        page_count=2,
        pdf_template_version="typst-1",
        api_key_id=key.id,
    )
    suggestion = Suggestion(
        user_id=user.id,
        from_app="applypilot",
        proposed_fact={
            "fact": {"type": "skill", "text": "Kafka"},
            "reason": "named in an application",
            "key_name": "ApplyPilot",
        },
    )
    ai_row = AIRequest(
        user_id=user.id,
        purpose="extract_facts",
        provider="claude",
        model="claude-haiku-5-5",
        tokens_in=1200,
        tokens_out=300,
    )
    interview = InterviewSession(
        user_id=user.id,
        target_fact_ids=[bullet.id],
        state={
            "turns": [
                {
                    "turn_number": 1,
                    "kind": "question",
                    "question": "How many batch jobs did the team move?",
                    "target_fact_id": str(bullet.id),
                }
            ],
            "answers": [{"text": "We moved 23 of them."}],
        },
    )
    quota = ResumeQuota(api_key_id=key.id, day=date(2026, 12, 17), user_id=user.id, attempts=2)
    session.add_all([resume, suggestion, ai_row, interview, quota])
    session.flush()
    return {
        "user": user,
        "email": email,
        "plaintext_key": plaintext_key,
        "key": key,
        "facts": {
            "role": role,
            "bullet": bullet,
            "skill": skill,
            "education": education,
            "unverified": unverified,
            "private": private,
            "link": link,
        },
        "source": source,
        "resume": resume,
    }


def test_fixture_user_has_rows_in_every_table(db_session):
    data = make_full_user(db_session)
    counts = count_rows(db_session, data["user"].id)
    assert set(counts) == set(USER_TABLES)
    assert all(n >= 1 for n in counts.values()), counts


def test_export_raw_holds_everything_and_matches_contract(db_session):
    data = make_full_user(db_session)
    other = make_full_user(db_session)
    user = data["user"]

    raw = export_raw(db_session, user.id, current_consent_version=CONSENT_VERSION)
    assert tuple(raw) == CONTRACT_RAW_KEYS + EXTRA_RAW_KEYS
    assert contract_errors("RawExport", contract_raw_export(raw)) == []
    text = json.dumps(raw)  # plain JSON all the way down

    # Account and consent.
    assert raw["account"]["id"] == str(user.id)
    assert raw["account"]["consent"]["version"] == CONSENT_VERSION
    assert raw["account"]["consent"]["consent_at"].endswith("Z")
    assert raw["account"]["consent_current"] is True
    assert export_raw(db_session, user.id)["account"]["consent_current"] is False

    # Decrypted contact and answers.
    assert raw["contact"]["name"] == "Meera Iyer"
    assert raw["contact"]["linkedin_url"] == CONTACT.links[0]
    assert raw["contact"]["github_url"] == CONTACT.links[1]
    assert {k: raw["answers"][k] for k in ANSWERS} == ANSWERS

    # Sources with extracted text, every fact in every state.
    assert raw["sources"][0]["extracted_text"].startswith("Engineering Manager")
    assert raw["sources"][0]["fact_count"] == 2  # role and bullet; the link fact is contact data
    fact_ids = {f["id"] for f in raw["facts"]}
    link_id = str(data["facts"]["link"].id)
    assert fact_ids == {str(f.id) for f in data["facts"].values()} - {link_id}
    # Link facts are not a contract FactType: kept out of `facts`, still exported in `tables`.
    assert link_id in {row["id"] for row in raw["tables"]["facts"]}
    for fact in raw["facts"]:
        assert contract_errors("Fact", fact) == []
        assert_verified_at_pairing(fact)
    statuses = {f["status"] for f in raw["facts"]}
    assert statuses == {"verified", "unverified"}
    assert raw["export_warnings"] == []
    skill = next(f for f in raw["facts"] if f["id"] == str(data["facts"]["skill"].id))
    assert skill["evidence"] == {
        "source": "interview",
        "quote": "stated in interview on 2026-12-15",
        "stated_on": "2026-12-15",
    }

    assert raw["profile_version"] == 1
    assert raw["profile_versions"][0]["version"] == 1
    assert len(raw["profile_versions"][0]["fact_ids"]) == 4
    assert raw["resumes"][0]["id"] == "res_" + data["resume"].id.hex
    assert raw["suggestions"][0]["key_name"] == "ApplyPilot"
    assert raw["interview_sessions"][0]["answers"] == [{"text": "We moved 23 of them."}]
    assert raw["ai_usage"] == {"total_requests": 1, "by_purpose": {"extract_facts": 1}}

    # API keys: metadata only, never the key or its hash.
    assert raw["api_keys"][0]["prefix"] == data["key"].prefix
    assert raw["api_keys"][0]["scopes"] == ["profile:read", "resumes:write"]
    assert data["plaintext_key"] not in text
    assert data["key"].key_hash not in text
    assert user.password_hash not in text
    assert "password_hash" not in text and "key_hash" not in text

    # Nothing of the other user.
    for fact in other["facts"].values():
        assert str(fact.id) not in text
    assert str(other["user"].id) not in text

    # Timestamps are ISO-8601 UTC.
    assert raw["exported_at"].endswith("Z")
    assert all(f["created_at"].endswith("Z") for f in raw["facts"])


def test_export_raw_tables_hold_every_exportable_column(db_session):
    """The notice and the export agree: every column marked export=full is in every row."""
    data = make_full_user(db_session)
    user = data["user"]
    tables = export_raw(db_session, user.id)["tables"]

    for field in PRIVACY_FIELDS:
        if field.export == "full":
            rows = tables[field.table]
            assert rows, f"no {field.table} rows exported"
            key = export_column_key(field.column)
            assert all(key in row for row in rows), f"{field.table}.{field.column} not exported"
        elif field.export == "count_only":
            assert field.table not in tables
        else:  # never
            for row in tables.get(field.table, []):
                assert field.column not in row

    # Encrypted columns come out decrypted.
    assert tables["users"][0]["email"] == data["email"]
    assert tables["users"][0]["email_hash"] == user.email_hash
    assert tables["contacts"][0]["links"] == list(CONTACT.links)
    assert tables["contacts"][0]["phone"] == CONTACT.phone
    assert tables["form_answers"][0]["preferred_cities"] == ["Hyderabad", "Bengaluru"]
    assert tables["form_answers"][0]["current_ctc_lpa"] == 42.5
    assert tables["resumes"][0]["pdf_template_version"] == "typst-1"
    assert tables["resumes"][0]["api_key_id"] == str(data["key"].id)
    assert tables["resume_quota"][0]["attempts"] == 2
    assert tables["interview_sessions"][0]["target_fact_ids"] == [str(data["facts"]["bullet"].id)]


def test_export_json_resume_only_verified_resume_facts(db_session):
    data = make_full_user(db_session)
    doc = export_json_resume(db_session, data["user"].id)
    assert contract_errors("JsonResume", doc) == []
    for key in ("basics", *JSON_RESUME_SECTIONS, "meta"):
        assert key in doc

    facts = data["facts"]
    assert doc["basics"]["name"] == "Meera Iyer"
    assert doc["basics"]["label"] == "Engineering Manager, Halcyon Ridge Technology Centre"
    assert doc["basics"]["location"] == {"city": "Hyderabad"}
    assert doc["work"] == [
        {
            "name": "Halcyon Ridge Technology Centre",
            "position": "Engineering Manager",
            "startDate": "2021-06",
            "highlights": [facts["bullet"].text],
        }
    ]
    assert doc["education"][0]["studyType"] == "B.E."
    assert doc["education"][0]["area"] == "Computer Science & Engg."
    assert doc["education"][0]["score"] == "CGPA 8.1"  # as in the contract example
    assert doc["skills"] == [{"name": "Java"}]
    assert doc["awards"] == []  # the only award is private

    text = json.dumps(doc)
    assert facts["unverified"].text not in text and str(facts["unverified"].id) not in text
    assert facts["private"].text not in text
    assert str(facts["link"].id) not in text  # links come only from the contact record
    assert "42.5" not in text and "notice_period" not in text  # private answers never included

    proofcv = doc["meta"]["proofcv"]
    assert proofcv["fact_ids"]["work"] == [[str(facts["role"].id), str(facts["bullet"].id)]]
    assert proofcv["fact_ids"]["education"] == [[str(facts["education"].id)]]
    assert proofcv["profile_version"] == 1


def test_export_survives_an_undecryptable_column(db_session):
    """One corrupt value (or a rotated key) must not block the right of access."""
    from sqlalchemy import update

    from app.db.models import Contact, FormAnswers
    from app.security.crypto import encrypt_str

    data = make_full_user(db_session)
    user_id = data["user"].id
    db_session.execute(
        update(Contact).where(Contact.user_id == user_id).values(name_enc=b"corrupt-token")
    )
    db_session.execute(
        update(FormAnswers)
        .where(FormAnswers.user_id == user_id)
        .values(current_ctc_lpa_enc=encrypt_str("Meera's CTC, not JSON"))
    )
    db_session.flush()
    db_session.expire_all()

    raw = export_raw(db_session, user_id)
    tables = raw["tables"]
    assert tables["contacts"][0]["name"] == {"error": "could not decrypt"}
    assert tables["contacts"][0]["phone"] == CONTACT.phone  # the rest is still there
    assert tables["form_answers"][0]["current_ctc_lpa"] == {"error": "could not decrypt"}
    assert tables["form_answers"][0]["preferred_cities"] == ["Hyderabad", "Bengaluru"]
    assert "contacts.name_enc: could not decrypt" in raw["export_warnings"]
    assert "form_answers.current_ctc_lpa_enc: could not decrypt" in raw["export_warnings"]
    assert raw["contact"] is None  # the friendly view could not be built; tables has the rest
    assert "Meera's CTC" not in json.dumps(raw)
    assert len(raw["facts"]) == 6

    doc = export_json_resume(db_session, user_id)
    assert "name" not in doc["basics"]
    assert doc["meta"]["proofcv"]["warnings"] == ["contacts: could not decrypt"]
    assert doc["work"][0]["position"] == "Engineering Manager"


def test_export_unknown_user(db_session):
    with pytest.raises(UserNotFound):
        export_raw(db_session, uuid.uuid4())
    with pytest.raises(UserNotFound):
        export_json_resume(db_session, uuid.uuid4())


@pytest.mark.parametrize("commit", [True, False])
def test_delete_everything_leaves_zero_rows(db_session, commit):
    data = make_full_user(db_session)
    other = make_full_user(db_session)
    user_id = data["user"].id
    before = count_rows(db_session, user_id)
    other_before = count_rows(db_session, other["user"].id)

    deleted = delete_everything(db_session, user_id, commit=commit)

    assert deleted == before
    assert deleted["users"] == 1 and deleted["facts"] == 7
    assert count_rows(db_session, user_id) == {name: 0 for name in USER_TABLES}
    assert db_session.get(User, user_id) is None
    # The API key stops working at once.
    assert apikeys.verify_key(db_session, data["plaintext_key"], touch=False) is None
    # Nobody else's data is touched.
    assert count_rows(db_session, other["user"].id) == other_before
    assert apikeys.verify_key(db_session, other["plaintext_key"], touch=False) is not None

    with pytest.raises(UserNotFound):
        delete_everything(db_session, user_id, commit=commit)


def test_delete_raises_if_rows_survive(db_session, monkeypatch):
    data = make_full_user(db_session)
    user_id = data["user"].id
    from app.privacy import delete as delete_module

    real = delete_module.count_rows
    calls = {"n": 0}

    def fake_count(session, uid):
        calls["n"] += 1
        counts = real(session, uid)
        if calls["n"] > 1:  # pretend a cascade was missing
            counts["facts"] = 3
        return counts

    monkeypatch.setattr(delete_module, "count_rows", fake_count)
    with pytest.raises(DeletionIncomplete) as excinfo:
        delete_everything(db_session, user_id, commit=False)
    assert excinfo.value.remaining == {"facts": 3}
    assert "Meera" not in str(excinfo.value)
