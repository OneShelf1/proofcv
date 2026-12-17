"""Fact review for the web app: list, create, edit, verify, reject, restore.

Every change that can alter the verified, resume-visible set calls
:func:`app.tailor.profile.current_profile_version`, which snapshots a new profile version when
the set changed. Functions only flush; the caller commits.

Facts typed by hand start ``unverified`` like every other fact (CLAUDE.md rule 3) and must not
carry contact details (rule 5): those belong in the encrypted contact record.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.redact import find_contact_data
from app.db.models import Fact, FactStatus, FactType, FactVisibility, Source
from app.ids import from_fact_id
from app.privacy.export import fact_view
from app.security.contacts import load_contact
from app.tailor.profile import current_profile_version

MANUAL_QUOTE = "entered by candidate"
CONTRACT_TYPES = tuple(t.value for t in FactType if t is not FactType.LINK)
EDITABLE = (
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
    "visibility",
)

_SUGGESTION_EVIDENCE_RE = re.compile(
    r"^accepted from .{1,64} suggestion on (?P<date>\d{4}-\d{2}-\d{2}): (?P<quote>.*)$", re.S
)
_YM_RE = re.compile(r"^(\d{4}-(0[1-9]|1[0-2]))(-\d{2})?$")


class FactNotFound(LookupError):  # noqa: N818 - reads as "fact not found"
    """Unknown, malformed, link-typed or another account's fact id (HTTP 404)."""


class InvalidTransition(Exception):  # noqa: N818 - contract error code invalid_transition
    """The fact is not in a state this action applies to (HTTP 409)."""


class FactInvalid(ValueError):  # noqa: N818 - a ValueError for 422
    """Bad field values. ``field`` names the offending field; the message holds no fact text."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


# --------------------------------------------------------------------------- views


def _ym(value: str | None) -> str | None:
    """Stored partial dates as the contract's ``YYYY-MM`` (a bare year has no month: null)."""
    if not value:
        return None
    match = _YM_RE.match(value)
    return match.group(1) if match else None


def fact_out(row: Fact, source_kind: str | None = None) -> dict[str, Any]:
    """The app contract's ``Fact`` for a stored row."""
    out = fact_view(row, source_kind)
    suggestion = _SUGGESTION_EVIDENCE_RE.match(row.evidence or "")
    if suggestion:
        out["evidence"] = {
            "source": "suggestion",
            "quote": suggestion.group("quote"),
            "stated_on": suggestion.group("date"),
        }
    out["start_date"] = _ym(out["start_date"])
    out["end_date"] = _ym(out["end_date"])
    if out["confidence"] is None:
        out["confidence"] = 0.0
    return out


def _source_kinds(session: Session, user_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = session.execute(select(Source.id, Source.kind).where(Source.user_id == user_id))
    return {sid: getattr(kind, "value", kind) for sid, kind in rows}


def fact_out_with_source(session: Session, row: Fact) -> dict[str, Any]:
    kind = None
    if row.source_id is not None:
        src = session.get(Source, row.source_id)
        kind = None if src is None else getattr(src.kind, "value", src.kind)
    return fact_out(row, kind)


# --------------------------------------------------------------------------- reading


def get_row(session: Session, user_id: uuid.UUID, fact_id: str, *, lock: bool = False) -> Fact:
    try:
        fid = from_fact_id(fact_id)
    except ValueError:
        raise FactNotFound("Not found.") from None
    stmt = select(Fact).where(Fact.id == fid, Fact.user_id == user_id, Fact.type != FactType.LINK)
    if lock:
        stmt = stmt.with_for_update()
    row = session.scalars(stmt).first()
    if row is None:
        raise FactNotFound("Not found.")
    return row


def list_facts(
    session: Session,
    user_id: uuid.UUID,
    *,
    status: str | None = None,
    type: str | None = None,  # noqa: A002 - the contract's query name
    q: str | None = None,
) -> list[dict[str, Any]]:
    """Facts for review. Without ``status``: unverified and verified (not rejected).

    Order: unverified first, lowest confidence first; then the rest newest first.
    """
    stmt = select(Fact).where(Fact.user_id == user_id, Fact.type != FactType.LINK)
    if status is not None:
        stmt = stmt.where(Fact.status == FactStatus(status))
    else:
        stmt = stmt.where(Fact.status != FactStatus.REJECTED)
    if type is not None:
        stmt = stmt.where(Fact.type == FactType(type))
    rows = list(session.scalars(stmt))
    if q:
        needle = q.casefold()

        def hit(row: Fact) -> bool:
            hay = [row.text or "", row.organization or "", row.title or "", *(row.skills or [])]
            return any(needle in h.casefold() for h in hay)

        rows = [r for r in rows if hit(r)]
    unverified = [r for r in rows if r.status == FactStatus.UNVERIFIED]
    rest = [r for r in rows if r.status != FactStatus.UNVERIFIED]
    unverified.sort(
        key=lambda r: (r.confidence if r.confidence is not None else 0.0, r.created_at, r.id.hex)
    )
    rest.sort(key=lambda r: (r.created_at, r.id.hex), reverse=True)
    kinds = _source_kinds(session, user_id)
    return [fact_out(r, kinds.get(r.source_id)) for r in unverified + rest]


# --------------------------------------------------------------------------- writing


def _check_no_contact(session: Session, user_id: uuid.UUID, fields: dict[str, Any]) -> None:
    """422 when a free-text field holds contact data (known values or patterns)."""
    contact = load_contact(session, user_id)
    for name in ("text", "organization", "title", "evidence_quote"):
        value = fields.get(name)
        if isinstance(value, str) and find_contact_data(value, contact):
            raise FactInvalid(name, "Contact details belong in the contact record, not in a fact.")
    for skill in fields.get("skills") or []:
        if find_contact_data(skill, contact):
            raise FactInvalid("skills", "Contact details belong in the contact record.")


def _check_dates(fields: dict[str, Any]) -> None:
    for name in ("start_date", "end_date"):
        value = fields.get(name)
        if value is not None and not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", str(value)):
            raise FactInvalid(name, "Use YYYY-MM.")


def _clean_skills(skills: Any) -> list[str]:
    out: list[str] = []
    for skill in skills or []:
        name = str(skill).strip()
        if name and name.casefold() not in {s.casefold() for s in out}:
            out.append(name)
    return out


def create_fact(session: Session, user_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """A fact the candidate typed: ``unverified``, confidence 1, evidence ``manual``."""
    if data.get("type") not in CONTRACT_TYPES:
        raise FactInvalid("type", "Unknown fact type.")
    _check_dates(data)
    _check_no_contact(session, user_id, data)
    quote = (data.get("evidence_quote") or "").strip() or MANUAL_QUOTE
    row = Fact(
        id=uuid.uuid4(),
        user_id=user_id,
        type=FactType(data["type"]),
        text=data["text"].strip(),
        organization=data.get("organization"),
        title=data.get("title"),
        start_date=data.get("start_date"),
        end_date=data.get("end_date"),
        metrics=[{"value": m["value"], "unit": m["unit"]} for m in data.get("metrics") or []],
        skills=_clean_skills(data.get("skills")),
        source_id=None,
        source_quote=quote,
        evidence=f"manual: {quote}",
        status=FactStatus.UNVERIFIED,
        confidence=1.0,
        visibility=FactVisibility(data.get("visibility") or "resume"),
    )
    session.add(row)
    session.flush()
    session.refresh(row)
    return fact_out(row, None)


def update_fact(
    session: Session, user_id: uuid.UUID, fact_id: str, changes: dict[str, Any]
) -> dict[str, Any]:
    """Edit given fields (the candidate's own words; a verified fact stays verified)."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise FactInvalid(sorted(unknown)[0], "This field cannot be changed here.")
    if not changes:
        raise FactInvalid("body", "Give at least one field to change.")
    row = get_row(session, user_id, fact_id, lock=True)
    if "type" in changes and changes["type"] not in CONTRACT_TYPES:
        raise FactInvalid("type", "Unknown fact type.")
    if "text" in changes and not (changes["text"] or "").strip():
        raise FactInvalid("text", "Text cannot be empty.")
    _check_dates(changes)
    _check_no_contact(session, user_id, changes)
    for key, value in changes.items():
        if key == "type":
            row.type = FactType(value)
        elif key == "visibility":
            row.visibility = FactVisibility(value)
        elif key == "skills":
            row.skills = _clean_skills(value)
        elif key == "metrics":
            row.metrics = [{"value": m["value"], "unit": m["unit"]} for m in value or []]
        elif key == "text":
            row.text = value.strip()
        else:
            setattr(row, key, value)
    session.flush()
    current_profile_version(session, user_id)
    return fact_out_with_source(session, row)


def verify_fact(session: Session, user_id: uuid.UUID, fact_id: str) -> dict[str, Any]:
    """``unverified`` -> ``verified``; verified is a no-op; rejected is 409."""
    row = get_row(session, user_id, fact_id, lock=True)
    if row.status == FactStatus.REJECTED:
        raise InvalidTransition("A rejected fact must be restored before it can be verified.")
    if row.status == FactStatus.UNVERIFIED:
        row.status = FactStatus.VERIFIED
        row.verified_at = datetime.now(UTC)
        session.flush()
        current_profile_version(session, user_id)
    return fact_out_with_source(session, row)


def reject_fact(session: Session, user_id: uuid.UUID, fact_id: str) -> dict[str, Any]:
    """``unverified``/``verified`` -> ``rejected``; rejected is a no-op."""
    row = get_row(session, user_id, fact_id, lock=True)
    if row.status != FactStatus.REJECTED:
        row.status = FactStatus.REJECTED
        row.verified_at = None
        session.flush()
        current_profile_version(session, user_id)
    return fact_out_with_source(session, row)


def restore_fact(session: Session, user_id: uuid.UUID, fact_id: str) -> dict[str, Any]:
    """``rejected`` -> ``unverified``; any other state is 409."""
    row = get_row(session, user_id, fact_id, lock=True)
    if row.status != FactStatus.REJECTED:
        raise InvalidTransition("Only a rejected fact can be restored.")
    row.status = FactStatus.UNVERIFIED
    row.verified_at = None
    session.flush()
    current_profile_version(session, user_id)
    return fact_out_with_source(session, row)
