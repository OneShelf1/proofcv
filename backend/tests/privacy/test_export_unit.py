"""Export helpers without a database. All data is fictional."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.db.models import (
    Audience,
    Fact,
    FactStatus,
    FactType,
    FactVisibility,
    InterviewSession,
    Resume,
    Suggestion,
    SuggestionStatus,
)
from app.domain import ContactInfo
from app.privacy import export
from app.privacy.export import (
    JSON_RESUME_SECTIONS,
    build_json_resume,
    contact_view,
    evidence_view,
    fact_view,
    interview_view,
    iso,
    jsonable,
    resume_view,
    suggestion_view,
)
from tests.privacy.conftest import assert_verified_at_pairing, contract_errors

NOW = datetime(2026, 12, 17, 10, 30, tzinfo=UTC)
CONTACT = ContactInfo(
    name="Ananya Kulkarni",
    email="ananya.kulkarni@example.com",
    phone="+910000000042",
    city="Pune",
    links=(
        "https://www.linkedin.com/in/ananyak-fixture",
        "https://github.com/ananyak-fixture",
        "https://ananya.example.com",
        "https://blog.example.com/ananya",
    ),
)


def make_fact(
    type_: FactType,
    text: str,
    *,
    status: FactStatus = FactStatus.VERIFIED,
    visibility: FactVisibility = FactVisibility.RESUME,
    **fields,
) -> Fact:
    defaults = {
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": [],
        "source_id": None,
        "source_quote": None,
        "evidence": None,
        "confidence": 0.9,
    }
    defaults.update(fields)
    return Fact(
        id=uuid.uuid4(),
        user_id=uuid.UUID(int=1),
        type=type_,
        text=text,
        status=status,
        visibility=visibility,
        created_at=NOW - timedelta(days=1),
        verified_at=NOW if status == FactStatus.VERIFIED else None,
        **defaults,
    )


# --------------------------------------------------------------------------- value helpers


def test_iso_is_utc_with_z():
    assert iso(datetime(2026, 12, 17, 16, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))) == (
        "2026-12-17T10:30:00Z"
    )
    assert iso(datetime(2026, 12, 17, 10, 30)) == "2026-12-17T10:30:00Z"  # naive = UTC
    assert iso(date(2026, 12, 17)) == "2026-12-17"
    assert iso(None) is None


def test_jsonable_converts_and_refuses_bytes():
    uid = uuid.uuid4()
    value = {"id": uid, "at": NOW, "n": Decimal("0.5"), "s": FactStatus.VERIFIED, "l": (uid,)}
    assert jsonable(value) == {
        "id": str(uid),
        "at": "2026-12-17T10:30:00Z",
        "n": 0.5,
        "s": "verified",
        "l": [str(uid)],
    }
    with pytest.raises(TypeError):
        jsonable(b"ciphertext")


def test_export_column_key_strips_enc():
    assert export.export_column_key("name_enc") == "name"
    assert export.export_column_key("email_hash") == "email_hash"


# --------------------------------------------------------------------------- contract views


def test_contact_view_matches_contract_and_keeps_first_link_of_each_kind():
    view = contact_view(CONTACT)
    assert view == {
        "name": "Ananya Kulkarni",
        "city": "Pune",
        "phone": "+910000000042",
        "email": "ananya.kulkarni@example.com",
        "linkedin_url": "https://www.linkedin.com/in/ananyak-fixture",
        "github_url": "https://github.com/ananyak-fixture",
        "portfolio_url": "https://ananya.example.com",
    }
    assert contract_errors("Contact", view) == []
    assert contact_view(None) is None
    assert contract_errors("Contact", contact_view(ContactInfo(email="a@example.com"))) == []


def test_evidence_view_from_importer_line():
    fact = make_fact(
        FactType.SKILL,
        "Python",
        evidence="resume_pdf (page 1): Programming Languages : C, Python",
        source_quote="Python",
    )
    assert evidence_view(fact, "pdf") == {
        "source": "resume_pdf",
        "quote": "Python",
        "stated_on": None,
    }


def test_evidence_view_interview_and_fallbacks():
    interview = make_fact(FactType.BULLET, "x", evidence="stated in interview on 2026-12-15")
    assert evidence_view(interview, None) == {
        "source": "interview",
        "quote": "stated in interview on 2026-12-15",
        "stated_on": "2026-12-15",
    }
    from_source = make_fact(FactType.SKILL, "Go", source_quote="Go")
    assert evidence_view(from_source, "linkedin")["source"] == "linkedin_export"
    typed = make_fact(FactType.SKILL, "Go")
    assert evidence_view(typed, None) == {"source": "manual", "quote": "", "stated_on": None}


def test_fact_view_matches_contract():
    fact = make_fact(
        FactType.BULLET,
        "Worked on payments module of the merchant app.",
        organization="Ambar Fintech Labs Pvt Ltd",
        start_date="2025-05",
        end_date="2025-07",
        metrics=[{"value": 3, "unit": "screens"}],
        skills=["Java"],
        source_id=uuid.uuid4(),
        source_quote="Worked on payments module",
        evidence="resume_pdf: Worked on payments module",
    )
    view = fact_view(fact, "pdf")
    assert contract_errors("Fact", view) == []
    assert_verified_at_pairing(view)
    assert view["status"] == "verified" and view["verified_at"] == "2026-12-17T10:30:00Z"
    for status in (FactStatus.UNVERIFIED, FactStatus.REJECTED):
        other = fact_view(make_fact(FactType.SKILL, "Go", status=status), None)
        assert other["verified_at"] is None
        assert contract_errors("Fact", other) == []
        assert_verified_at_pairing(other)


def test_verified_at_pairing_check_catches_a_mismatch():
    """The contract validator ignores if/then/else, so the pairing has its own check."""
    view = fact_view(make_fact(FactType.SKILL, "Go"), None)
    with pytest.raises(AssertionError):
        assert_verified_at_pairing({**view, "verified_at": None})
    with pytest.raises(AssertionError):
        assert_verified_at_pairing({**view, "status": "unverified"})


def test_link_facts_are_not_a_contract_fact_type():
    """Why the raw export keeps link facts out of ``facts`` (they stay in ``tables.facts``)."""
    link = fact_view(make_fact(FactType.LINK, "https://github.com/ananyak-fixture"), None)
    assert any("$.type" in error for error in contract_errors("Fact", link))


def _resume(**fields) -> Resume:
    values = {
        "id": uuid.uuid4(),
        "user_id": uuid.UUID(int=1),
        "profile_version": 3,
        "job_ref": "jp_backend-engineer-pune",
        "audience": Audience.STARTUP,
        "template": "fresher",
        "sections": [
            {"heading": "Experience", "bullets": [{"text": "Built X", "fact_ids": ["f1"]}]}
        ],
        "summary": None,
        "honesty_report": {
            "passed": True,
            "dropped_bullets": [],
            "code_checks": [],
            "judge": [],
            "checked_at": "2026-12-17T10:30:00Z",
        },
        "keyword_coverage": {"covered": ["Java"], "missing": ["Go"], "score": 0.5},
        "gaps": [{"skill": "Go", "reason": "no verified fact"}],
        "page_count": 1,
        "created_at": NOW,
    }
    values.update(fields)
    return Resume(**values)


def test_resume_view_matches_contract_except_unknown_job_hash():
    resume = _resume(
        job_ref=json.dumps(
            {
                "source": "pasted",
                "job_id": None,
                "title": "Backend Engineer",
                "company_name": "Kestrel Payments",
                "description_sha256": "a" * 64,
            }
        )
    )
    view = resume_view(resume)
    assert view["id"] == "res_" + resume.id.hex
    assert view["sections"] == [
        {"name": "Experience", "bullets": [{"text": "Built X", "fact_ids": ["f1"]}]}
    ]
    assert view["keyword_coverage"] == {"covered": ["Java"], "missing": ["Go"]}  # no score
    assert contract_errors("Resume", view) == []


def test_resume_view_never_invents_a_job_hash():
    view = resume_view(_resume(job_ref="jp_backend-engineer-pune", keyword_coverage=None))
    assert view["job_ref"] == {
        "source": "jobpulse",
        "job_id": "jp_backend-engineer-pune",
        "title": None,
        "company_name": None,
        "description_sha256": None,
    }
    assert view["keyword_coverage"] == {"covered": [], "missing": []}


def test_suggestion_view_both_storage_shapes():
    flat = Suggestion(
        id=uuid.uuid4(),
        from_app="applypilot",
        proposed_fact={"type": "skill", "text": "Docker", "reason": "seen in a cover letter"},
        status=SuggestionStatus.PENDING,
        created_at=NOW,
    )
    view = suggestion_view(flat)
    assert view["fact"] == {"type": "skill", "text": "Docker"}
    assert view["reason"] == "seen in a cover letter"
    assert view["id"].startswith("sug_")
    assert contract_errors("Suggestion", view) == []

    nested = Suggestion(
        id=uuid.uuid4(),
        from_app="applypilot",
        proposed_fact={
            "fact": {"type": "skill", "text": "Docker"},
            "reason": "r",
            "key_name": "ApplyPilot",
        },
        status=SuggestionStatus.ACCEPTED,
        created_at=NOW,
    )
    view = suggestion_view(nested)
    assert view["key_name"] == "ApplyPilot" and view["status"] == "accepted"
    assert contract_errors("Suggestion", view) == []


def test_interview_view_matches_contract():
    session = InterviewSession(
        id=uuid.uuid4(),
        state={
            "turns": [
                {"turn_number": 1, "kind": "question", "question": "Q?", "target_fact_id": "f"}
            ],
            "answers": [{"text": "An answer"}],
            "transcript": [],
        },
        created_at=NOW,
    )
    view = interview_view(session)
    assert contract_errors("InterviewSessionExport", view) == []
    empty = interview_view(InterviewSession(id=uuid.uuid4(), state={}, created_at=NOW))
    assert empty["turns"] == [] and empty["answers"] == []


def test_interview_view_reads_the_ai_layer_transcript():
    """``app.ai.base.interview_turn`` reads ``state["transcript"]``; an interview module
    storing that layout must not export empty turns and answers."""
    target = str(uuid.uuid4())
    session = InterviewSession(
        id=uuid.uuid4(),
        target_fact_ids=[uuid.UUID(target)],
        state={
            "facts": [],
            "transcript": [
                {"role": "interviewer", "text": "What did the service do?"},
                {"role": "candidate", "text": "It handled refunds."},
                {"role": "system", "text": "internal note"},
                {"role": "interviewer", "text": "How many users?", "target_fact_id": "f-2"},
                {"role": "candidate", "dont_know": True},
            ],
        },
        created_at=NOW,
    )
    view = interview_view(session)
    assert view["turns"] == [
        {
            "turn_number": 1,
            "kind": "question",
            "question": "What did the service do?",
            "target_fact_id": target,
        },
        {
            "turn_number": 2,
            "kind": "question",
            "question": "How many users?",
            "target_fact_id": "f-2",
        },
    ]
    assert view["answers"] == [{"text": "It handled refunds."}, {"dont_know": True}]
    assert contract_errors("InterviewSessionExport", view) == []

    # Several targets: the question's target is never guessed.
    two = InterviewSession(
        id=uuid.uuid4(),
        target_fact_ids=[uuid.uuid4(), uuid.uuid4()],
        state={"transcript": [{"role": "interviewer", "text": "Q?"}]},
        created_at=NOW,
    )
    assert "target_fact_id" not in interview_view(two)["turns"][0]


# --------------------------------------------------------------------------- links


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://www.linkedin.com/in/x-fixture", "linkedin"),
        ("https://in.linkedin.com/in/x-fixture", "linkedin"),
        ("linkedin.com/in/x-fixture", "linkedin"),
        ("https://github.com/x-fixture", "github"),
        ("https://www.github.com/x-fixture", "github"),
        ("https://x-fixture.github.io", "portfolio"),
        ("https://gist.github.com/x-fixture", "portfolio"),
        ("https://mygithubpage.example.com", "portfolio"),
        ("https://linkedin.example.com/in/x", "portfolio"),
        ("https://notlinkedin.com/in/x", "portfolio"),
        ("not a url [", "portfolio"),
    ],
)
def test_link_kind_uses_the_host_not_a_substring(url, kind):
    assert export.link_kind(url) == kind


def test_github_io_portfolio_does_not_hide_the_github_profile():
    contact = ContactInfo(
        name="Ananya Kulkarni",
        links=("https://ananyak-fixture.github.io", "https://github.com/ananyak-fixture"),
    )
    view = contact_view(contact)
    assert view["github_url"] == "https://github.com/ananyak-fixture"
    assert view["portfolio_url"] == "https://ananyak-fixture.github.io"
    doc = build_json_resume([], contact, profile_version=0, now=NOW)
    assert doc["basics"]["url"] == "https://ananyak-fixture.github.io"
    assert doc["basics"]["profiles"] == [
        {"network": "GitHub", "url": "https://github.com/ananyak-fixture"}
    ]


# --------------------------------------------------------------------------- unreadable values


def test_undecryptable_column_becomes_a_placeholder_and_a_warning(caplog):
    warnings: list[str] = []
    with caplog.at_level("WARNING", logger="proofcv.privacy"):
        value = export._decrypt_column("contacts", "name_enc", b"not-a-fernet-token", warnings)
    assert value == {"error": "could not decrypt"}
    assert warnings == ["contacts.name_enc: could not decrypt"]
    assert "not-a-fernet-token" not in caplog.text


def test_bad_json_plaintext_never_escapes_in_an_exception(caplog):
    from app.security.crypto import encrypt_str

    plaintext = "CTC 42.5 lakh, fictional"
    token = encrypt_str(plaintext)  # valid token, not JSON
    warnings: list[str] = []
    with caplog.at_level("DEBUG"):
        value = export._decrypt_column("form_answers", "current_ctc_lpa_enc", token, warnings)
    assert value == {"error": "could not decrypt"}
    assert warnings == ["form_answers.current_ctc_lpa_enc: could not decrypt"]
    assert plaintext not in caplog.text
    # Readable values still come through.
    good = encrypt_str(json.dumps(42.5))
    assert export._decrypt_column("form_answers", "current_ctc_lpa_enc", good, warnings) == 42.5


def test_unreadable_contact_record_does_not_block_the_export(monkeypatch):
    def broken(session, user_id):
        json.loads("Ananya Kulkarni is not JSON")  # a JSONDecodeError carrying plaintext

    monkeypatch.setattr(export.contacts, "load_contact", broken)
    warnings: list[str] = []
    assert export.load_contact_safe(None, uuid.uuid4(), warnings) is None
    assert warnings == ["contacts: could not decrypt"]


def test_missing_encryption_key_is_not_swallowed(monkeypatch):
    """No key at all is a configuration error, not one unreadable value."""
    from app.config import get_settings
    from app.security.crypto import CryptoConfigError

    monkeypatch.setenv("ENCRYPTION_KEY", "")  # overrides any .env.local value
    get_settings.cache_clear()
    with pytest.raises(CryptoConfigError):
        export._decrypt_column("contacts", "name_enc", b"x", [])


# --------------------------------------------------------------------------- JSON Resume


def _profile() -> dict[str, Fact]:
    f = {
        "intern": make_fact(
            FactType.ROLE,
            "Software Developer Intern at Ambar Fintech Labs",
            organization="Ambar Fintech Labs Pvt Ltd",
            title="Software Developer Intern",
            start_date="2025-05",
            end_date="2025-07",
        ),
        "old_role": make_fact(
            FactType.ROLE,
            "Trainee at Ambar Fintech Labs",
            organization="Ambar Fintech Labs Pvt Ltd",
            title="Trainee",
            start_date="2024-01",
            end_date="2024-03",
        ),
        "bullet": make_fact(
            FactType.BULLET,
            "Worked on payments module of the merchant app.",
            organization="ambar fintech labs pvt ltd",
            title="Software Developer Intern",
        ),
        "trainee_bullet": make_fact(
            FactType.BULLET,
            "Wrote unit tests for the ledger.",
            organization="Ambar Fintech Labs Pvt Ltd",
            start_date="2024-02",
        ),
        "orphan_bullet": make_fact(
            FactType.BULLET, "Organised a college fest.", organization="Some Club"
        ),
        "unverified_bullet": make_fact(
            FactType.BULLET,
            "Led the whole payments team.",
            organization="Ambar Fintech Labs Pvt Ltd",
            status=FactStatus.UNVERIFIED,
        ),
        "rejected_skill": make_fact(FactType.SKILL, "Kubernetes", status=FactStatus.REJECTED),
        "private_award": make_fact(
            FactType.AWARD, "Private biodata award", visibility=FactVisibility.PRIVATE
        ),
        "link": make_fact(FactType.LINK, "https://www.linkedin.com/in/ananyak-fixture"),
        "edu": make_fact(
            FactType.EDUCATION,
            "B.Tech in Computer Engineering, 84%",
            organization="Mulshi Valley College of Engineering, Pune",
            title="B.Tech (Computer Engineering)",
            start_date="2022",
            end_date="2026",
            metrics=[{"value": 84, "unit": "%"}],
        ),
        "edu12": make_fact(
            FactType.EDUCATION,
            "Class XII, 8.4 CGPA",
            organization="City Junior College",
            title="Class XII",
            end_date="2022",
            metrics=[{"value": 8.4, "unit": "CGPA/10"}],
        ),
        "java": make_fact(FactType.SKILL, "Java", skills=["Java"]),
        "java_again": make_fact(FactType.SKILL, "java", skills=["java"]),
        "python": make_fact(FactType.SKILL, "Python", skills=["Python"]),
        "project": make_fact(
            FactType.PROJECT,
            "Krishi Mitra - Crop Disease Detection App; Python, TensorFlow",
            title="Krishi Mitra - Crop Disease Detection App",
            start_date="2024-08",
            end_date="2024-10",
            skills=["Python", "TensorFlow"],
        ),
        "award": make_fact(
            FactType.AWARD,
            "Finalist at Deccan CodeSprint 2024 hackathon (Top 8 out of 150 teams)",
            organization="Deccan CodeSprint 2024",
            title="Finalist",
        ),
        "cert": make_fact(
            FactType.CERTIFICATION,
            "Programming, Data Structures and Algorithms using Python",
            organization="Bharat Open Learning",
            title="Programming, Data Structures and Algorithms using Python",
            start_date="2025-04",
        ),
        "lang": make_fact(FactType.LANGUAGE, "English"),
    }
    return f


def test_json_resume_uses_only_verified_resume_facts():
    f = _profile()
    doc = build_json_resume(list(f.values()), CONTACT, profile_version=7, now=NOW)

    assert contract_errors("JsonResume", doc) == []
    for key in ("basics", *JSON_RESUME_SECTIONS, "meta"):
        assert key in doc

    text = json.dumps(doc)
    for hidden in ("unverified_bullet", "rejected_skill", "private_award"):
        assert f[hidden].text not in text
        assert str(f[hidden].id) not in text
    assert str(f["link"].id) not in text

    # work: newest role first, bullets matched by organization + title / date range.
    assert doc["work"] == [
        {
            "name": "Ambar Fintech Labs Pvt Ltd",
            "position": "Software Developer Intern",
            "startDate": "2025-05",
            "endDate": "2025-07",
            "highlights": ["Worked on payments module of the merchant app."],
        },
        {
            "name": "Ambar Fintech Labs Pvt Ltd",
            "position": "Trainee",
            "startDate": "2024-01",
            "endDate": "2024-03",
            "highlights": ["Wrote unit tests for the ledger."],
        },
    ]
    proofcv = doc["meta"]["proofcv"]
    assert proofcv["fact_ids"]["work"] == [
        [str(f["intern"].id), str(f["bullet"].id)],
        [str(f["old_role"].id), str(f["trainee_bullet"].id)],
    ]
    assert proofcv["unplaced_fact_ids"] == [str(f["orphan_bullet"].id)]
    # Unplaced bullets keep their text in the document (never silently dropped).
    assert proofcv["unplaced"] == [
        {
            "fact_id": str(f["orphan_bullet"].id),
            "text": "Organised a college fest.",
            "organization": "Some Club",
        }
    ]
    assert proofcv["profile_version"] == 7
    assert proofcv["basics_fact_ids"] == [str(f["intern"].id)]

    assert doc["education"][0] == {
        "institution": "Mulshi Valley College of Engineering, Pune",
        "studyType": "B.Tech",
        "area": "Computer Engineering",
        "startDate": "2022",
        "endDate": "2026",
        "score": "84%",
    }
    assert doc["education"][1]["score"] == "CGPA/10 8.4"
    assert doc["skills"] == [{"name": "Java"}, {"name": "Python"}]
    assert proofcv["fact_ids"]["skills"][0] == [str(f["java"].id), str(f["java_again"].id)]
    assert doc["projects"][0]["name"] == "Krishi Mitra - Crop Disease Detection App"
    assert doc["projects"][0]["keywords"] == ["Python", "TensorFlow"]
    assert doc["awards"] == [
        {
            "title": "Finalist",
            "awarder": "Deccan CodeSprint 2024",
            "summary": "Finalist at Deccan CodeSprint 2024 hackathon (Top 8 out of 150 teams)",
        }
    ]
    assert doc["certificates"][0]["issuer"] == "Bharat Open Learning"
    assert doc["languages"] == [{"language": "English"}]

    # Every entry has its fact ids, one list per entry.
    for section in JSON_RESUME_SECTIONS:
        assert len(proofcv["fact_ids"][section]) == len(doc[section])
        assert all(ids for ids in proofcv["fact_ids"][section])

    assert doc["basics"] == {
        "name": "Ananya Kulkarni",
        "label": "Software Developer Intern, Ambar Fintech Labs Pvt Ltd",
        "email": "ananya.kulkarni@example.com",
        "phone": "+910000000042",
        "url": "https://ananya.example.com",
        "location": {"city": "Pune"},
        "profiles": [
            {"network": "LinkedIn", "url": "https://www.linkedin.com/in/ananyak-fixture"},
            {"network": "GitHub", "url": "https://github.com/ananyak-fixture"},
            {"network": "Website", "url": "https://blog.example.com/ananya"},
        ],
    }
    assert doc["meta"]["version"] == "v1.0.0"
    assert doc["meta"]["lastModified"] == "2026-12-17T10:30:00Z"


def test_json_resume_values_are_copied_never_written():
    """Every string in work/education/... comes verbatim from a fact or the contact record."""
    f = _profile()
    doc = build_json_resume(list(f.values()), CONTACT, profile_version=1, now=NOW)
    allowed: set[str] = set()
    for fact in f.values():
        for value in (fact.text, fact.organization, fact.title, fact.start_date, fact.end_date):
            if value:
                allowed.add(value)
        allowed.update(fact.skills or [])
    allowed.update({"B.Tech", "Computer Engineering", "84%", "CGPA/10 8.4"})  # split / formatted

    def strings(node):
        if isinstance(node, dict):
            for v in node.values():
                yield from strings(v)
        elif isinstance(node, list):
            for v in node:
                yield from strings(v)
        elif isinstance(node, str):
            yield node

    for section in JSON_RESUME_SECTIONS:
        for value in strings(doc[section]):
            assert value in allowed, f"{section}: {value!r} is not a stored value"


def test_json_resume_empty_profile_and_no_contact():
    doc = build_json_resume([], None, profile_version=0, now=NOW)
    assert contract_errors("JsonResume", doc) == []
    assert doc["basics"] == {}
    assert all(doc[s] == [] for s in JSON_RESUME_SECTIONS)
    assert doc["meta"]["proofcv"]["profile_version"] == 0


# --------------------------------------------------------------------------- bullet placement


def _acme_roles() -> tuple[Fact, Fact]:
    sde = make_fact(
        FactType.ROLE,
        "SDE at Acme Fixture Systems",
        organization="Acme Fixture Systems",
        title="SDE",
        start_date="2022-01",
    )
    intern = make_fact(
        FactType.ROLE,
        "Intern at Acme Fixture Systems",
        organization="Acme Fixture Systems",
        title="Intern",
        start_date="2020-01",
        end_date="2020-06",
    )
    return sde, intern


def _work_by_position(doc: dict) -> dict[str, list[str]]:
    return {entry["position"]: entry.get("highlights", []) for entry in doc["work"]}


def test_bullet_is_never_guessed_into_the_senior_role_at_the_same_org():
    """Intern then full-time at one company: a bullet that neither title nor date places
    must not land under the senior title (claim inflation by placement)."""
    sde, intern = _acme_roles()
    between = make_fact(
        FactType.BULLET,
        "Fixed flaky tests in the billing service.",
        organization="Acme Fixture Systems",
        start_date="2021-03",  # in neither role
    )
    undated = make_fact(FactType.BULLET, "Wrote API docs.", organization="Acme Fixture Systems")
    doc = build_json_resume([sde, intern, between, undated], None, profile_version=1, now=NOW)
    assert _work_by_position(doc) == {"SDE": [], "Intern": []}
    proofcv = doc["meta"]["proofcv"]
    assert proofcv["unplaced_fact_ids"] == [str(between.id), str(undated.id)]
    assert [u["text"] for u in proofcv["unplaced"]] == [between.text, undated.text]
    assert proofcv["fact_ids"]["work"] == [[str(sde.id)], [str(intern.id)]]


def test_bullet_placed_by_title_or_by_date_when_that_decides():
    sde, intern = _acme_roles()
    by_date = make_fact(
        FactType.BULLET,
        "Built an internal dashboard.",
        organization="Acme Fixture Systems",
        start_date="2020-03",
    )
    by_title = make_fact(
        FactType.BULLET,
        "Owned the payouts service.",
        organization="acme fixture systems",
        title="SDE",
    )
    unknown_title = make_fact(
        FactType.BULLET,
        "Reviewed designs.",
        organization="Acme Fixture Systems",
        title="Senior SDE",  # no verified role has this title
    )
    title_date_clash = make_fact(
        FactType.BULLET,
        "Ran the on-call rota.",
        organization="Acme Fixture Systems",
        title="SDE",
        start_date="2020-03",  # inside the intern range, not the SDE one
    )
    doc = build_json_resume(
        [sde, intern, by_date, by_title, unknown_title, title_date_clash],
        None,
        profile_version=1,
        now=NOW,
    )
    assert _work_by_position(doc) == {"SDE": [by_title.text], "Intern": [by_date.text]}
    assert doc["meta"]["proofcv"]["unplaced_fact_ids"] == [
        str(unknown_title.id),
        str(title_date_clash.id),
    ]


def test_year_only_bullet_date_is_compared_at_year_precision():
    sde, intern = _acme_roles()
    in_2020 = make_fact(
        FactType.BULLET, "Shipped a CLI.", organization="Acme Fixture Systems", start_date="2020"
    )
    doc = build_json_resume([sde, intern, in_2020], None, profile_version=1, now=NOW)
    assert _work_by_position(doc)["Intern"] == [in_2020.text]


def test_single_role_at_an_org_takes_undated_bullets_but_not_contradicting_ones():
    _, intern = _acme_roles()
    undated = make_fact(FactType.BULLET, "Wrote API docs.", organization="Acme Fixture Systems")
    later = make_fact(
        FactType.BULLET,
        "Led a migration.",
        organization="Acme Fixture Systems",
        start_date="2023-02",  # after the only verified role ended
    )
    doc = build_json_resume([intern, undated, later], None, profile_version=1, now=NOW)
    assert _work_by_position(doc) == {"Intern": [undated.text]}
    assert doc["meta"]["proofcv"]["unplaced_fact_ids"] == [str(later.id)]

    undated_role = make_fact(
        FactType.ROLE, "Analyst at Kite Fixture", organization="Kite Fixture", title="Analyst"
    )
    dated_bullet = make_fact(
        FactType.BULLET, "Built reports.", organization="Kite Fixture", start_date="2021-05"
    )
    doc = build_json_resume([undated_role, dated_bullet], None, profile_version=1, now=NOW)
    assert _work_by_position(doc) == {"Analyst": [dated_bullet.text]}


# --------------------------------------------------------------------------- grades


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (8.123456789, "8.123456789"),
        (1234567, "1234567"),
        (1234567.0, "1234567"),
        (84.0, "84"),
        (8.1, "8.1"),
        (0.00001, "0.00001"),
        (1.5e16, "15000000000000000"),
        (Decimal("9.50"), "9.5"),
        ("A+", "A+"),
    ],
)
def test_number_keeps_every_stored_digit(value, expected):
    assert export._number(value) == expected


def test_score_matches_the_stored_grade_and_the_contract_order():
    assert export._score([{"value": 8.1, "unit": "CGPA"}]) == "CGPA 8.1"  # contract example
    assert export._score([{"value": 8.123456789, "unit": "CGPA"}]) == "CGPA 8.123456789"
    assert export._score([{"value": 1234567, "unit": "marks"}]) == "marks 1234567"
    assert export._score([{"value": 84.5, "unit": "%"}]) == "84.5%"
    assert export._score([{"value": 91, "unit": "percent"}]) == "91%"
    assert export._score([{"value": 3, "unit": "projects"}]) is None


# --------------------------------------------------------------------------- skills


def test_skill_qualifier_is_never_stripped():
    hedged = make_fact(FactType.SKILL, "Familiar with Kubernetes", skills=["Kubernetes"])
    plain = make_fact(FactType.SKILL, "Kubernetes", skills=["Kubernetes"])
    doc = build_json_resume([hedged, plain], None, profile_version=1, now=NOW)
    assert doc["skills"] == [{"name": "Familiar with Kubernetes"}, {"name": "Kubernetes"}]
    assert doc["meta"]["proofcv"]["fact_ids"]["skills"] == [[str(hedged.id)], [str(plain.id)]]
