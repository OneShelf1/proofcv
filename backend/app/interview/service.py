"""The profile interview, backed by ``interview_sessions`` (phase 3).

Public functions (the shared wave-3 interface):

- ``start_session(session, user_id, provider, *, fact_ids=None) -> {"session_id", "turn"}``
- ``answer(session, user_id, session_id, *, text=None, dont_know=False, skip=False, provider)``
  ``-> turn``
- ``accept_proposal(session, user_id, session_id, n, *, text=None) -> fact dict`` (new,
  verified; the replaced fact is rejected)
- ``reject_proposal(session, user_id, session_id, n) -> None``
- ``pick_weakest(facts, n=5)`` (re-exported from :mod:`app.interview.weakness`)

A turn is ``contracts/schemas/interview_turn.schema.json`` plus ``turn_number`` (and, on
proposals, ``n``/``status``), plus ``target_fact`` (fact dict or None) and ``progress``
``{"index", "total"}``. A code-built proposal turn (AI_PROVIDER=none, or AI unusable) also has
``write_own_text: true`` and ``note``.

Every function only flushes; the caller commits. All state text is redacted of contact data
before it is stored (and before any AI call); ``target_fact_ids`` only ever holds this user's
fact ids.
"""

from __future__ import annotations

import copy
import json
import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.ai.redact import assert_no_contact_data
from app.db.models import Fact, FactStatus, FactType, FactVisibility, InterviewSession
from app.db.models import InterviewStatus as DBInterviewStatus
from app.domain import ContactInfo
from app.interview.decisions import (
    base_fact_id,
    build_accepted_fact,
    find_proposal,
    mark_decided,
    replaced_evidence,
    supersede_siblings,
)
from app.interview.engine import (
    Interviewer,
    clean_text,
    is_scripted_provider,
    new_state,
    proposal_view,
)
from app.interview.errors import FactNotFound, SessionFinished, SessionNotFound
from app.interview.weakness import INTERVIEW_TYPES, is_askable, pick_weakest
from app.privacy.export import fact_view
from app.security import contacts

logger = logging.getLogger("proofcv.interview")

MAX_TARGETS = 5

__all__ = [
    "accept_proposal",
    "answer",
    "get_interview",
    "pick_weakest",
    "reject_proposal",
    "start_session",
]


# --------------------------------------------------------------------------- helpers


def _uuid(value: uuid.UUID | str, error: type[Exception]) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise error("Not found.") from exc


def fact_dict(row: Fact) -> dict[str, Any]:
    """The app contract's ``Fact`` view (``app.privacy.export.fact_view``)."""
    return fact_view(row, None)


def _user_facts(session: Session, user_id: uuid.UUID) -> list[Fact]:
    """The user's facts except rejected ones, oldest first (stable order for ties)."""
    stmt = (
        select(Fact)
        .where(Fact.user_id == user_id, Fact.status != FactStatus.REJECTED)
        .order_by(Fact.created_at, Fact.id)
    )
    return list(session.scalars(stmt))


def _facts_by_ids(session: Session, user_id: uuid.UUID, ids: list[str]) -> dict[str, Fact]:
    wanted = []
    for raw in ids:
        try:
            wanted.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not wanted:
        return {}
    stmt = select(Fact).where(Fact.user_id == user_id, Fact.id.in_(wanted))
    return {str(row.id): row for row in session.scalars(stmt)}


def _load_row(
    session: Session, user_id: uuid.UUID, session_id: uuid.UUID | str
) -> InterviewSession:
    sid = _uuid(session_id, SessionNotFound)
    stmt = (
        select(InterviewSession)
        .where(InterviewSession.id == sid, InterviewSession.user_id == user_id)
        .with_for_update()
    )
    row = session.scalars(stmt).first()
    if row is None:
        raise SessionNotFound("No interview with that id.")
    return row


def _contact(session: Session, user_id: uuid.UUID) -> ContactInfo | None:
    # Fails closed: a missing ENCRYPTION_KEY raises instead of skipping name redaction.
    return contacts.load_contact(session, user_id)


def _clean_state(state: dict[str, Any], contact: ContactInfo | None) -> dict[str, Any]:
    """A copy of ``state`` whose free text is checked (and redacted) for contact data."""
    state = copy.deepcopy(state)
    for line in state.get("transcript", []):
        line["text"] = clean_text(str(line.get("text") or ""), contact)
    for item in state.get("answers", []):
        if "text" in item:
            item["text"] = clean_text(str(item["text"]), contact)
    for turn in state.get("turns", []):
        if "question" in turn:
            turn["question"] = clean_text(str(turn["question"]), contact)
        for view in turn.get("proposals") or []:
            view["text"] = clean_text(str(view["text"]), contact)
            view["evidence_quote"] = clean_text(str(view["evidence_quote"]), contact)
    for proposal in state.get("proposals", []):
        for key in ("text", "evidence_quote", "accepted_text"):
            if key in proposal and isinstance(proposal[key], str):
                proposal[key] = clean_text(proposal[key], contact)
    # Last line of defence: nothing stored may still hold contact data.
    assert_no_contact_data(json.dumps(_texts(state), ensure_ascii=False), contact)
    return state


def _texts(state: dict[str, Any]) -> list[str]:
    out = [str(line.get("text") or "") for line in state.get("transcript", [])]
    out += [str(item.get("text") or "") for item in state.get("answers", [])]
    for turn in state.get("turns", []):
        out.append(str(turn.get("question") or ""))
        for view in turn.get("proposals") or []:
            out += [str(view.get("text") or ""), str(view.get("evidence_quote") or "")]
    for proposal in state.get("proposals", []):
        out += [str(proposal.get(k) or "") for k in ("text", "evidence_quote", "accepted_text")]
    return out


def _save(
    session: Session, row: InterviewSession, state: dict[str, Any], contact: ContactInfo | None
) -> None:
    row.state = _clean_state(state, contact)
    flag_modified(row, "state")
    row.status = (
        DBInterviewStatus.DONE if state.get("status") == "done" else DBInterviewStatus.ACTIVE
    )
    session.flush()


def _engine(
    session: Session,
    user_id: uuid.UUID,
    state: dict[str, Any],
    provider: Any,
    contact: ContactInfo | None,
) -> Interviewer:
    rows = _user_facts(session, user_id)
    by_id = {str(row.id): fact_dict(row) for row in rows}
    # Targets rejected or deleted since the start are absent: the engine skips them.
    targets = {fid: by_id[fid] for fid in state["targets"] if fid in by_id}
    roles = [fact for fact in by_id.values() if fact["type"] == "role"]
    return Interviewer(
        state,
        targets,
        provider,
        contact=contact,
        context_facts=roles,
        provider_kwargs={"contact": contact, "session": session, "user_id": user_id},
    )


def _bump_profile_version(session: Session, user_id: uuid.UUID) -> int | None:
    """``app.tailor.profile.current_profile_version`` when that module exists (built in
    parallel); otherwise nothing, and the next caller of it snapshots the change."""
    try:
        from app.tailor.profile import current_profile_version
    except ImportError:
        logger.info("app.tailor.profile not available; profile version not bumped here")
        return None
    return current_profile_version(session, user_id)


# --------------------------------------------------------------------------- public


def start_session(
    session: Session,
    user_id: uuid.UUID | str,
    provider: Any,
    *,
    fact_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Start an interview about ``fact_ids`` (up to 5) or the 5 weakest facts.

    Returns ``{"session_id": str, "turn": turn}``. With nothing to ask about, the first turn
    is ``done`` and the session is stored as done. Raises FactNotFound for a ``fact_ids``
    entry that is not this user's askable (bullet/role/project, not rejected/private) fact,
    and ValueError for more than 5 ids or duplicates.
    """
    uid = _uuid(user_id, SessionNotFound)
    rows = _user_facts(session, uid)
    facts = [fact_dict(row) for row in rows]
    if fact_ids is not None:
        ids = [str(f) for f in fact_ids]
        if not ids or len(ids) > MAX_TARGETS or len(set(ids)) != len(ids):
            raise ValueError(f"fact_ids must hold 1 to {MAX_TARGETS} distinct ids")
        by_id = {fact["id"]: fact for fact in facts}
        targets = []
        for fid in ids:
            fact = by_id.get(fid)
            if fact is None or not is_askable(fact):
                raise FactNotFound(
                    "A fact to ask about is unknown, rejected, private or not a "
                    f"{'/'.join(sorted(INTERVIEW_TYPES))} fact."
                )
            targets.append(fact)
    else:
        targets = pick_weakest(facts, MAX_TARGETS)

    contact = _contact(session, uid)
    mode = "scripted" if is_scripted_provider(provider) else "ai"
    state = new_state([t["id"] for t in targets], mode)
    row = InterviewSession(
        user_id=uid,
        target_fact_ids=[uuid.UUID(t["id"]) for t in targets],
        state={},
        status=DBInterviewStatus.ACTIVE,
    )
    session.add(row)
    session.flush()
    engine = Interviewer(
        state,
        {t["id"]: t for t in targets},
        provider,
        contact=contact,
        context_facts=[f for f in facts if f["type"] == "role"],
        provider_kwargs={"contact": contact, "session": session, "user_id": uid},
    )
    turn = engine.next_turn()
    _save(session, row, engine.state, contact)
    logger.info("interview started targets=%d mode=%s", len(targets), mode)
    return {"session_id": str(row.id), "turn": turn}


def answer(
    session: Session,
    user_id: uuid.UUID | str,
    session_id: uuid.UUID | str,
    *,
    text: str | None = None,
    dont_know: bool = False,
    skip: bool = False,
    provider: Any,
) -> dict[str, Any]:
    """Record exactly one of ``text`` / ``dont_know`` / ``skip`` and return the next turn.

    On a proposal turn there is no question; any reply (``skip=True`` is the natural one)
    moves on to the next fact without storing anything. Raises SessionNotFound,
    SessionFinished, or InvalidAnswer (a ValueError).
    """
    uid = _uuid(user_id, SessionNotFound)
    row = _load_row(session, uid, session_id)
    if row.status != DBInterviewStatus.ACTIVE:
        raise SessionFinished("This interview is finished; start a new one.")
    contact = _contact(session, uid)
    state = copy.deepcopy(row.state)
    engine = _engine(session, uid, state, provider, contact)
    turn = engine.answer(text=text, dont_know=dont_know, skip=skip)
    _save(session, row, engine.state, contact)
    return turn


def accept_proposal(
    session: Session,
    user_id: uuid.UUID | str,
    session_id: uuid.UUID | str,
    n: int,
    *,
    text: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Turn proposal ``n`` into a NEW verified fact and reject the fact it replaces.

    The new fact copies type/organization/title/dates/visibility from the replaced fact (or,
    for a new-fact proposal, the target), has ``evidence`` ``stated in interview on
    <YYYY-MM-DD>: "<quote>"`` and ``source_quote`` = the quote, ``confidence`` 1. ``text`` is
    the candidate's own wording (AI_PROVIDER=none proposals ask for it); it passes the same
    code checks. Returns the new fact as the app contract's ``Fact`` (with
    ``replaces_fact_id``). Raises SessionNotFound, ProposalNotFound, AlreadyDecided,
    FactNotFound or ProposalInvalid.
    """
    uid = _uuid(user_id, SessionNotFound)
    row = _load_row(session, uid, session_id)
    state = copy.deepcopy(row.state)
    proposal = find_proposal(state, n)
    base_id = base_fact_id(proposal)
    replaces_id = proposal.get("replaces_fact_id")
    rows = _facts_by_ids(session, uid, [base_id, str(proposal["target_fact_id"])])
    contact = _contact(session, uid)
    when = today or datetime.now(UTC).date()
    new_fields = build_accepted_fact(
        state,
        n,
        {fid: fact_dict(r) for fid, r in rows.items()},
        today=when,
        text=text,
        contact=contact,
    )

    now = datetime.now(UTC)
    fact = Fact(
        id=uuid.uuid4(),
        user_id=uid,
        type=FactType(new_fields["type"]),
        text=new_fields["text"],
        organization=new_fields["organization"],
        title=new_fields["title"],
        start_date=new_fields["start_date"],
        end_date=new_fields["end_date"],
        metrics=new_fields["metrics"],
        skills=new_fields["skills"],
        source_id=None,
        source_quote=new_fields["source_quote"],
        evidence=new_fields["evidence"],
        status=FactStatus.VERIFIED,
        confidence=new_fields["confidence"],
        visibility=FactVisibility(new_fields["visibility"]),
        verified_at=now,
    )
    session.add(fact)
    session.flush()

    old = rows.get(str(replaces_id)) if replaces_id else None
    if old is not None and old.status != FactStatus.REJECTED:
        old.status = FactStatus.REJECTED
        old.verified_at = None
        old.evidence = replaced_evidence(old.evidence, str(fact.id), when)

    mark_decided(state, n, "accepted", fact_id=str(fact.id), text=text.strip() if text else None)
    supersede_siblings(state, n)
    _save(session, row, state, contact)
    _bump_profile_version(session, uid)
    session.refresh(fact)
    out = fact_dict(fact)
    out["replaces_fact_id"] = replaces_id
    return out


def reject_proposal(
    session: Session, user_id: uuid.UUID | str, session_id: uuid.UUID | str, n: int
) -> None:
    """Mark proposal ``n`` rejected. No fact is created or changed."""
    uid = _uuid(user_id, SessionNotFound)
    row = _load_row(session, uid, session_id)
    state = copy.deepcopy(row.state)
    mark_decided(state, n, "rejected")
    _save(session, row, state, _contact(session, uid))


def get_interview(
    session: Session, user_id: uuid.UUID | str, session_id: uuid.UUID | str
) -> dict[str, Any]:
    """``{session_id, status, turn (the last one, decorated), proposals}`` for the UI/API."""
    uid = _uuid(user_id, SessionNotFound)
    row = _load_row(session, uid, session_id)
    state = copy.deepcopy(row.state)
    engine = _engine(session, uid, state, None, None)
    return {
        "session_id": str(row.id),
        "status": state.get("status", "active"),
        "turn": engine.current_turn(),
        "proposals": [proposal_view(p) for p in state.get("proposals", [])],
    }
