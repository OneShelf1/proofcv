"""The interview service against the Neon dev branch (marker ``db``).

Each test runs inside one transaction that is rolled back (fixtures from tests/security).
All data is fictional: the fixture candidates' facts and contact details.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.ai.none import NoneProvider
from app.db.models import (
    Fact,
    FactStatus,
    FactType,
    FactVisibility,
    InterviewSession,
    InterviewStatus,
    ProfileVersion,
)
from app.interview import (
    AlreadyDecided,
    FactNotFound,
    ProposalInvalid,
    SessionFinished,
    SessionNotFound,
    accept_proposal,
    answer,
    get_interview,
    reject_proposal,
    start_session,
)
from app.interview.engine import SCRIPTED_QUESTIONS, STEPS
from app.privacy.export import interview_view
from app.security import auth, contacts
from tests.interview.helpers import (
    DK,
    SCRIPTS,
    SKIP,
    ScriptedAI,
    fixture_contact,
    fixture_facts,
    script_proposals,
)

pytestmark = pytest.mark.db

PASSWORD = "fictional-pass-123"  # noqa: S105 - test-only, fictional
TODAY = date(2026, 12, 17)


def _user(db_session, slug: str):
    user = auth.signup(db_session, f"fixture-{uuid.uuid4().hex[:10]}@example.com", PASSWORD)
    contacts.save_contact(db_session, user.id, fixture_contact(slug))
    db_session.flush()
    return user


def _load_facts(db_session, user_id, slug: str) -> dict[str, uuid.UUID]:
    """Insert the fixture's facts (unverified) with distinct created_at; fixture id -> uuid."""
    start = datetime(2026, 12, 1, tzinfo=UTC)
    ids = {}
    for i, fact in enumerate(fixture_facts(slug)):
        row = Fact(
            id=uuid.uuid4(),
            user_id=user_id,
            type=FactType(fact["type"]),
            text=fact["text"],
            organization=fact["organization"],
            title=fact["title"],
            start_date=fact["start_date"],
            end_date=fact["end_date"],
            metrics=fact["metrics"],
            skills=fact["skills"],
            source_quote=fact["source_quote"],
            status=FactStatus.UNVERIFIED,
            visibility=FactVisibility.RESUME,
            created_at=start + timedelta(seconds=i),
        )
        db_session.add(row)
        ids[fact["id"]] = row.id
    db_session.flush()
    return ids


def _run(db_session, user_id, session_id, first_turn, replies_by_uuid, provider):
    """Answer every question with the scripted replies, reloading state from the DB each time."""
    turns = [first_turn]
    while turns[-1]["kind"] != "done":
        turn = turns[-1]
        db_session.expire_all()  # prove the next step reads the persisted state
        if turn["kind"] == "proposal":
            turns.append(answer(db_session, user_id, session_id, skip=True, provider=provider))
            continue
        row = db_session.get(InterviewSession, uuid.UUID(session_id))
        step = row.state["cursor"]["step"]
        reply = replies_by_uuid.get(turn["target_fact_id"], {}).get(step, DK)
        kwargs = reply if isinstance(reply, dict) else {"text": reply}
        turns.append(answer(db_session, user_id, session_id, provider=provider, **kwargs))
        assert len(turns) < 100
    return turns


def _replies(slug, ids):
    return {str(ids[fid]): s["replies"] for fid, s in SCRIPTS[slug].items()}


def _proposals(slug, ids):
    return {str(ids[fid]): p for fid, p in script_proposals(slug).items()}


def test_ai_interview_persists_and_accepting_creates_verified_facts(db_session):
    slug = "dev4y_rahul"
    user = _user(db_session, slug)
    ids = _load_facts(db_session, user.id, slug)
    provider = ScriptedAI(proposals=_proposals(slug, ids))

    started = start_session(db_session, user.id, provider)
    session_id = started["session_id"]
    row = db_session.get(InterviewSession, uuid.UUID(session_id))
    expected_targets = [
        "dev4y_rahul-f08",
        "dev4y_rahul-f38",
        "dev4y_rahul-f07",
        "dev4y_rahul-f39",
        "dev4y_rahul-f40",
    ]
    assert row.target_fact_ids == [ids[f] for f in expected_targets]
    assert row.status == InterviewStatus.ACTIVE
    assert started["turn"]["kind"] == "question"
    assert started["turn"]["target_fact"]["id"] == str(ids["dev4y_rahul-f08"])

    turns = _run(db_session, user.id, session_id, started["turn"], _replies(slug, ids), provider)
    db_session.expire_all()
    row = db_session.get(InterviewSession, uuid.UUID(session_id))
    assert row.status == InterviewStatus.DONE
    state = row.state
    assert {"transcript", "proposals", "cursor", "turns", "answers"} <= set(state)
    assert len(state["proposals"]) == 4  # f07 was skipped
    assert [t["turn_number"] for t in state["turns"]] == list(range(1, len(turns) + 1))
    # The AI calls were made with the stored contact so the provider can redact, and logged
    # against this user.
    assert all(kw["user_id"] == user.id for kw in provider.kwargs)
    assert all(kw["contact"].name == "Rahul Menon" for kw in provider.kwargs)

    with pytest.raises(SessionFinished):
        answer(db_session, user.id, session_id, text="one more", provider=provider)

    # Accept the latency proposal: new verified fact, old one rejected, profile version bumped.
    f39 = str(ids["dev4y_rahul-f39"])
    n = next(p["n"] for p in state["proposals"] if p["target_fact_id"] == f39)
    new = accept_proposal(db_session, user.id, session_id, n, today=TODAY)
    assert new["status"] == "verified"
    assert new["verified_at"] is not None
    assert new["replaces_fact_id"] == f39
    assert new["evidence"] == {
        "source": "interview",
        "quote": "stated in interview on 2026-12-17",
        "stated_on": "2026-12-17",
    }
    db_session.expire_all()
    new_row = db_session.get(Fact, uuid.UUID(new["id"]))
    quote = "p95 latency of the payment status API came down from 800ms to 300ms"
    assert new_row.evidence == f'stated in interview on 2026-12-17: "{quote}"'
    assert new_row.source_quote == quote
    assert new_row.organization == "Rupeeline Technologies Pvt Ltd"
    assert new_row.title == "Backend Engineer"
    assert new_row.type == FactType.BULLET
    assert new_row.confidence == 1.0
    assert new_row.metrics == [{"value": 800, "unit": "ms"}, {"value": 300, "unit": "ms"}]
    assert "Redis" in new_row.skills
    old = db_session.get(Fact, ids["dev4y_rahul-f39"])
    assert old.status == FactStatus.REJECTED
    assert old.verified_at is None
    assert new["id"] in old.evidence
    versions = db_session.scalars(
        select(ProfileVersion).where(ProfileVersion.user_id == user.id)
    ).all()
    assert any(uuid.UUID(new["id"]) in v.fact_ids for v in versions)

    with pytest.raises(AlreadyDecided):
        accept_proposal(db_session, user.id, session_id, n, today=TODAY)

    # Reject another one: no fact changes.
    other = next(p["n"] for p in state["proposals"] if p["n"] != n)
    before = db_session.scalars(select(Fact).where(Fact.user_id == user.id)).all()
    reject_proposal(db_session, user.id, session_id, other)
    after = db_session.scalars(select(Fact).where(Fact.user_id == user.id)).all()
    assert len(before) == len(after)
    view = get_interview(db_session, user.id, session_id)
    statuses = {p["n"]: p["status"] for p in view["proposals"]}
    assert statuses[n] == "accepted" and statuses[other] == "rejected"
    assert view["turn"]["kind"] == "done"

    # The stored layout is readable by the raw export.
    exported = interview_view(db_session.get(InterviewSession, uuid.UUID(session_id)))
    assert exported["turns"] and exported["answers"]
    assert {"skip": True} in exported["answers"] and {"dont_know": True} in exported["answers"]


def test_state_never_holds_contact_data(db_session):
    slug = "fresher_ananya"
    user = _user(db_session, slug)
    ids = _load_facts(db_session, user.id, slug)
    provider = ScriptedAI(proposals=_proposals(slug, ids))
    started = start_session(db_session, user.id, provider)
    target = started["turn"]["target_fact_id"]
    answer(
        db_session,
        user.id,
        started["session_id"],
        text="Ananya Kulkarni here, +91 90000 00042, ananya.kulkarni@example.com, I wrote it",
        provider=provider,
    )
    db_session.expire_all()
    row = db_session.get(InterviewSession, uuid.UUID(started["session_id"]))
    stored = json.dumps(row.state)
    sent = json.dumps(provider.calls)
    for value in ("Ananya Kulkarni", "90000 00042", "ananya.kulkarni@example.com"):
        assert value not in stored
        assert value not in sent
    assert row.state["transcript"][1]["target_fact_id"] == target


def test_none_mode_flow_with_the_candidates_own_text(db_session):
    slug = "gcc_manager_meera"
    user = _user(db_session, slug)
    ids = _load_facts(db_session, user.id, slug)
    target = str(ids["gcc_manager_meera-f27"])
    provider = NoneProvider()
    started = start_session(db_session, user.id, provider, fact_ids=[target])
    replies = SCRIPTS[slug]["gcc_manager_meera-f27"]["replies"]
    turns = _run(
        db_session, user.id, started["session_id"], started["turn"], {target: replies}, provider
    )
    questions = [t["question"] for t in turns if t["kind"] == "question"]
    assert questions == [SCRIPTED_QUESTIONS[s] for s in STEPS]
    proposal_turn = next(t for t in turns if t["kind"] == "proposal")
    assert proposal_turn["write_own_text"] is True

    with pytest.raises(ProposalInvalid) as exc:
        accept_proposal(
            db_session,
            user.id,
            started["session_id"],
            0,
            text="Delivered the recon platform, saving INR 5 crore per year",
            today=TODAY,
        )
    assert "number_not_in_answers" in exc.value.reasons

    own = "Delivered the payments reconciliation platform; moved 23 nightly batch jobs to AWS"
    new = accept_proposal(db_session, user.id, started["session_id"], 0, text=own, today=TODAY)
    assert new["text"] == own
    assert new["status"] == "verified"
    assert new["organization"] == "Halcyon Ridge Technology Centre"
    row = db_session.get(Fact, uuid.UUID(new["id"]))
    assert row.evidence.startswith('stated in interview on 2026-12-17: "recon platform went live')
    assert db_session.get(Fact, ids["gcc_manager_meera-f27"]).status == FactStatus.REJECTED


def test_sessions_and_facts_are_scoped_to_their_owner(db_session):
    slug = "dev4y_rahul"
    owner = _user(db_session, slug)
    ids = _load_facts(db_session, owner.id, slug)
    stranger = _user(db_session, "fresher_ananya")
    started = start_session(
        db_session, owner.id, NoneProvider(), fact_ids=[str(ids["dev4y_rahul-f38"])]
    )
    with pytest.raises(SessionNotFound):
        answer(db_session, stranger.id, started["session_id"], skip=True, provider=NoneProvider())
    with pytest.raises(SessionNotFound):
        accept_proposal(db_session, stranger.id, started["session_id"], 0)
    with pytest.raises(SessionNotFound):
        answer(db_session, owner.id, "not-a-uuid", skip=True, provider=NoneProvider())
    with pytest.raises(FactNotFound):
        start_session(
            db_session, stranger.id, NoneProvider(), fact_ids=[str(ids["dev4y_rahul-f38"])]
        )
    with pytest.raises(FactNotFound):  # a skill fact is not an interview target
        skill = next(
            fid for fid, f in zip(ids, fixture_facts(slug), strict=True) if f["type"] == "skill"
        )
        start_session(db_session, owner.id, NoneProvider(), fact_ids=[str(ids[skill])])


def test_nothing_to_ask_about_is_done_at_once(db_session):
    user = _user(db_session, "dev4y_rahul")
    started = start_session(db_session, user.id, NoneProvider())
    assert started["turn"]["kind"] == "done"
    row = db_session.get(InterviewSession, uuid.UUID(started["session_id"]))
    assert row.status == InterviewStatus.DONE
    assert row.target_fact_ids == []


def test_skip_and_dont_know_are_persisted(db_session):
    slug = "dev4y_rahul"
    user = _user(db_session, slug)
    ids = _load_facts(db_session, user.id, slug)
    f38 = str(ids["dev4y_rahul-f38"])
    f07 = str(ids["dev4y_rahul-f07"])
    provider = NoneProvider()
    started = start_session(db_session, user.id, provider, fact_ids=[f07, f38])
    replies = {f07: {"action": SKIP}, f38: SCRIPTS[slug]["dev4y_rahul-f38"]["replies"]}
    _run(db_session, user.id, started["session_id"], started["turn"], replies, provider)
    row = db_session.get(InterviewSession, uuid.UUID(started["session_id"]))
    assert row.state["skipped"] == [f07]
    assert row.state["dont_know"] == {f38: ["scale"]}
    (proposal,) = row.state["proposals"]
    new = accept_proposal(db_session, user.id, started["session_id"], proposal["n"], today=TODAY)
    assert new["metrics"] == []
    assert not any(ch.isdigit() for ch in new["text"])
