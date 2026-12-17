"""Facts proposed by other apps (``POST /api/v1/suggestions``), pending the candidate's review.

A suggestion is never a fact until the candidate accepts it. Accepting is the candidate's
verification, so the server refuses any structured value the candidate's words do not back:
every skill and every metric value of the accepted fact must appear in the fact text or in
the candidate's evidence text (CLAUDE.md rules 1 and 3). Functions only flush; the caller
commits.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.redact import find_contact_data
from app.db.models import Fact, FactStatus, FactType, FactVisibility, Suggestion, SuggestionStatus
from app.honesty import extract_numbers
from app.ids import from_suggestion_id
from app.privacy.export import suggestion_view
from app.security.contacts import load_contact
from app.services.facts import CONTRACT_TYPES, fact_out
from app.tailor.profile import current_profile_version

FACT_KEYS = (
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
)
_YM = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")


class SuggestionNotFound(LookupError):  # noqa: N818
    """Unknown, malformed or another account's suggestion id (HTTP 404)."""


class AlreadyDecided(Exception):  # noqa: N818 - contract error code already_decided
    """The suggestion was already accepted or rejected (HTTP 409)."""


class SuggestionInvalid(ValueError):  # noqa: N818 - a ValueError for 422
    """``field`` names the offending field; the message names no contact values."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


# --------------------------------------------------------------------------- helpers


def _term_in(term: str, text: str) -> bool:
    """``term`` appears in ``text`` as a whole word or phrase, ignoring case."""
    term = " ".join(term.split())
    if not term:
        return False
    pattern = r"(?<![\w])" + r"\s+".join(re.escape(p) for p in term.split()) + r"(?![\w])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _numbers(text: str) -> set[float]:
    out: set[float] = set()
    for number in extract_numbers(text):
        out.add(round(float(number.value), 6))
    for match in re.finditer(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            out.add(round(float(match.group(0).replace(",", "")), 6))
        except ValueError:
            continue
    return out


def unbacked_values(fact: dict[str, Any], evidence: str) -> tuple[list[str], list[float]]:
    """Skills and metric values of ``fact`` that neither its text nor ``evidence`` states."""
    corpus = f"{fact.get('text') or ''}\n{evidence}"
    skills = [s for s in fact.get("skills") or [] if not _term_in(str(s), corpus)]
    numbers = _numbers(corpus)
    metrics = []
    for metric in fact.get("metrics") or []:
        value = metric.get("value") if isinstance(metric, dict) else None
        if not isinstance(value, int | float) or round(float(value), 6) not in numbers:
            metrics.append(value)
    return skills, metrics


def _row(session: Session, user_id: uuid.UUID, suggestion_id: str, *, lock: bool) -> Suggestion:
    try:
        sid = from_suggestion_id(suggestion_id)
    except ValueError:
        raise SuggestionNotFound("Not found.") from None
    stmt = select(Suggestion).where(Suggestion.id == sid, Suggestion.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    row = session.scalars(stmt).first()
    if row is None:
        raise SuggestionNotFound("Not found.")
    return row


def _suggested_fact(row: Suggestion) -> dict[str, Any]:
    proposed = row.proposed_fact or {}
    fact = proposed["fact"] if isinstance(proposed.get("fact"), dict) else proposed
    return {key: fact[key] for key in FACT_KEYS if key in fact}


# --------------------------------------------------------------------------- public


def create_pending(
    session: Session,
    user_id: uuid.UUID,
    *,
    fact: dict[str, Any],
    reason: str,
    from_app: str,
    key_name: str,
    api_key_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Store a ``pending`` suggestion sent with an API key; returns the contract Suggestion.

    The fact must be a contract ``SuggestedFact`` with no contact details. Raises
    SuggestionInvalid.
    """
    clean = {key: fact[key] for key in FACT_KEYS if key in fact}
    if clean.get("type") not in CONTRACT_TYPES:
        raise SuggestionInvalid("fact.type", "Unknown fact type.")
    if not isinstance(clean.get("text"), str) or not clean["text"].strip():
        raise SuggestionInvalid("fact.text", "Text is required.")
    for name in ("start_date", "end_date"):
        if clean.get(name) is not None and not _YM.match(str(clean[name])):
            raise SuggestionInvalid(f"fact.{name}", "Use YYYY-MM.")
    contact = load_contact(session, user_id)
    texts = [clean.get("text"), clean.get("organization"), clean.get("title"), reason]
    texts += list(clean.get("skills") or [])
    if any(isinstance(t, str) and find_contact_data(t, contact) for t in texts):
        raise SuggestionInvalid("fact", "A suggestion must not contain contact details.")
    row = Suggestion(
        id=uuid.uuid4(),
        user_id=user_id,
        from_app=str(from_app)[:64],
        proposed_fact={
            "fact": clean,
            "reason": reason,
            "key_name": key_name,
            "api_key_id": None if api_key_id is None else str(api_key_id),
        },
        status=SuggestionStatus.PENDING,
    )
    session.add(row)
    session.flush()
    session.refresh(row)
    return suggestion_view(row)


def list_suggestions(
    session: Session, user_id: uuid.UUID, status: str = "pending"
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(Suggestion)
        .where(Suggestion.user_id == user_id, Suggestion.status == SuggestionStatus(status))
        .order_by(Suggestion.created_at.desc(), Suggestion.id)
    )
    return [suggestion_view(r) for r in rows]


def accept(
    session: Session,
    user_id: uuid.UUID,
    suggestion_id: str,
    *,
    evidence: str,
    skills: list[str] | None = None,
    metrics: list[dict[str, Any]] | None = None,
    today: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Accept a pending suggestion: a new VERIFIED fact backed by the candidate's ``evidence``.

    ``skills`` / ``metrics`` may only drop suggested items. Every remaining skill and metric
    value must appear in the fact text or the evidence (checked here, server-side). Returns
    ``(suggestion, fact)``. Raises SuggestionNotFound, AlreadyDecided, SuggestionInvalid.
    """
    row = _row(session, user_id, suggestion_id, lock=True)
    if row.status != SuggestionStatus.PENDING:
        raise AlreadyDecided("This item was already accepted or rejected.")
    evidence = (evidence or "").strip()
    if not evidence:
        raise SuggestionInvalid("evidence", "Say in your own words what backs this fact.")
    contact = load_contact(session, user_id)
    if find_contact_data(evidence, contact):
        raise SuggestionInvalid("evidence", "Contact details belong in the contact record.")

    fact = _suggested_fact(row)
    suggested_skills = list(fact.get("skills") or [])
    if skills is not None:
        allowed = {s.casefold(): s for s in suggested_skills}
        for skill in skills:
            if skill.casefold() not in allowed:
                raise SuggestionInvalid("skills", "Only suggested skills can be kept.")
        fact["skills"] = [allowed[s.casefold()] for s in dict.fromkeys(skills)]
    suggested_metrics = [dict(m) for m in fact.get("metrics") or []]
    if metrics is not None:
        for metric in metrics:
            if not any(
                m.get("value") == metric["value"] and m.get("unit") == metric["unit"]
                for m in suggested_metrics
            ):
                raise SuggestionInvalid("metrics", "Only suggested metrics can be kept.")
        fact["metrics"] = [{"value": m["value"], "unit": m["unit"]} for m in metrics]

    bad_skills, bad_metrics = unbacked_values(fact, evidence)
    if bad_skills:
        raise SuggestionInvalid(
            "skills",
            f"{len(bad_skills)} skill(s) are not named in the fact text or your evidence; "
            "drop them or describe them in your evidence.",
        )
    if bad_metrics:
        raise SuggestionInvalid(
            "metrics",
            f"{len(bad_metrics)} number(s) are not stated in the fact text or your evidence; "
            "drop them or state them in your evidence.",
        )

    now = today or datetime.now(UTC)
    new = Fact(
        id=uuid.uuid4(),
        user_id=user_id,
        type=FactType(fact["type"]),
        text=str(fact["text"]).strip(),
        organization=fact.get("organization"),
        title=fact.get("title"),
        start_date=fact.get("start_date"),
        end_date=fact.get("end_date"),
        metrics=[{"value": m["value"], "unit": m["unit"]} for m in fact.get("metrics") or []],
        skills=list(fact.get("skills") or []),
        source_id=None,
        source_quote=evidence,
        evidence=f"accepted from {row.from_app} suggestion on {now.date().isoformat()}: {evidence}",
        status=FactStatus.VERIFIED,
        confidence=1.0,
        visibility=FactVisibility.RESUME,
        verified_at=now,
    )
    session.add(new)
    row.status = SuggestionStatus.ACCEPTED
    row.decided_at = now
    session.flush()
    current_profile_version(session, user_id)
    session.refresh(new)
    return suggestion_view(row), fact_out(new)


def reject(session: Session, user_id: uuid.UUID, suggestion_id: str) -> dict[str, Any]:
    """Mark a pending suggestion rejected; no fact is created. Returns the Suggestion."""
    row = _row(session, user_id, suggestion_id, lock=True)
    if row.status != SuggestionStatus.PENDING:
        raise AlreadyDecided("This item was already accepted or rejected.")
    row.status = SuggestionStatus.REJECTED
    row.decided_at = datetime.now(UTC)
    session.flush()
    return suggestion_view(row)
