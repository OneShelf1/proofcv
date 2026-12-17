"""Persist one import: the extracted text (never the uploaded bytes), the new unverified facts
(duplicates merged into existing facts), and the contact details found.

The importers (``app.importers``) are pure; this module owns the database side. Functions only
flush; the caller commits.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Fact, FactStatus, FactType, FactVisibility, Source, SourceKind
from app.domain import ContactInfo
from app.importers import ImportResult, merge_duplicates
from app.security.answers import validate_answers
from app.security.contacts import load_contact, save_contact
from app.services.facts import fact_out

CONTACT_NOT_SAVED_WARNING = (
    "Contact details were found in this source but not saved, because your contact record "
    "already has them. Check them on the Contact page."
)
ANSWER_KEYS = (
    "notice_period_days",
    "current_ctc_lpa",
    "expected_ctc_lpa",
    "preferred_cities",
    "relocation",
    "work_authorization",
)
_WORK_AUTH_WORDS = {
    "indian_citizen": ("citizen", "indian national"),
    "oci_card_holder": ("oci",),
    "requires_sponsorship": ("sponsor", "visa"),
}
_MERGE_FIELDS = ("organization", "title", "start_date", "end_date")


def _empty_contact(contact: ContactInfo | None) -> bool:
    """No contact record, or only the login email that signup seeds."""
    return contact is None or not (contact.name or contact.phone or contact.city or contact.links)


def store_contact(
    session: Session, user_id: uuid.UUID, found: ContactInfo | None
) -> tuple[bool, ContactInfo | None]:
    """Save ``found`` when the user has no contact details yet; returns (saved, stored contact).

    An existing record is never overwritten by an import: the candidate edits it themselves.
    """
    stored = load_contact(session, user_id)
    if found is None or not (found.name or found.phone or found.city or found.email or found.links):
        return False, stored
    if not _empty_contact(stored):
        return False, stored
    merged = ContactInfo(
        name=found.name,
        email=(stored.email if stored is not None and stored.email else found.email),
        phone=found.phone,
        city=found.city,
        links=tuple(found.links),
    )
    save_contact(session, user_id, merged)
    return True, merged


def suggested_answers(private: dict[str, Any] | None) -> dict[str, Any]:
    """The contract's ``AnswersSuggestion``: only valid fields that were found. Not saved."""
    if not private:
        return {}
    out: dict[str, Any] = {}
    for key in ANSWER_KEYS:
        if key not in private or private[key] is None:
            continue
        value = private[key]
        if key == "work_authorization":
            if not isinstance(value, str):
                continue
            words = value.casefold()
            mapped = value if value in _WORK_AUTH_WORDS or value == "other" else None
            for code, hints in _WORK_AUTH_WORDS.items():
                if mapped is None and any(h in words for h in hints):
                    mapped = code
            if mapped is None:
                continue
            value = mapped
        try:
            validate_answers({key: value})
        except ValueError:
            continue
        out[key] = value
    return out


def _as_import_dict(row: Fact) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "type": getattr(row.type, "value", row.type),
        "text": row.text,
        "organization": row.organization,
        "title": row.title,
        "start_date": row.start_date,
        "end_date": row.end_date,
        "metrics": list(row.metrics or []),
        "skills": list(row.skills or []),
        "source_quote": row.source_quote,
        "confidence": row.confidence,
        "evidence": row.evidence or "",
    }


def _merge_into_existing(row: Fact, merged: dict[str, Any]) -> None:
    """Keep every evidence line. A verified fact keeps its verified fields; an unverified one
    also takes empty fields and the union of skills from the merged result."""
    old_lines = [line for line in (row.evidence or "").splitlines() if line.strip()]
    for line in str(merged.get("evidence") or "").splitlines():
        if line.strip() and line not in old_lines:
            old_lines.append(line)
    row.evidence = "\n".join(old_lines)
    if row.status == FactStatus.VERIFIED:
        return
    for key in _MERGE_FIELDS:
        if getattr(row, key) in (None, "") and merged.get(key):
            setattr(row, key, merged[key])
    skills = list(row.skills or [])
    for skill in merged.get("skills") or []:
        if skill.casefold() not in {s.casefold() for s in skills}:
            skills.append(skill)
    row.skills = skills


def persist_import(session: Session, user_id: uuid.UUID, result: ImportResult) -> dict[str, Any]:
    """Store ``result`` and return the contract ``ImportResult``."""
    warnings = list(result.warnings or [])
    saved, _ = store_contact(session, user_id, result.contact)
    if (
        result.contact is not None
        and not saved
        and (result.contact.name or result.contact.phone or result.contact.links)
    ):
        warnings.append(CONTACT_NOT_SAVED_WARNING)

    source = Source(
        id=uuid.uuid4(),
        user_id=user_id,
        kind=SourceKind(result.kind),
        label=(result.label or "")[:200] or None,
        extracted_text=result.source_text,
    )
    session.add(source)
    session.flush()

    found = [f for f in result.facts if f.get("type") != FactType.LINK.value]
    incoming = merge_duplicates(found)  # duplicates inside this one source
    existing = list(
        session.scalars(
            select(Fact).where(
                Fact.user_id == user_id,
                Fact.type != FactType.LINK,
                Fact.status != FactStatus.REJECTED,
            )
        )
    )
    created: list[Fact] = []
    for fact in incoming:
        target = None
        for row in existing:
            pair = merge_duplicates([_as_import_dict(row), fact])
            if len(pair) == 1:
                target, merged = row, pair[0]
                break
        if target is not None:
            _merge_into_existing(target, merged)
            continue
        row = Fact(
            id=uuid.uuid4(),
            user_id=user_id,
            type=FactType(fact["type"]),
            text=fact["text"],
            organization=fact.get("organization"),
            title=fact.get("title"),
            start_date=fact.get("start_date"),
            end_date=fact.get("end_date"),
            metrics=[dict(m) for m in fact.get("metrics") or []],
            skills=list(fact.get("skills") or []),
            source_id=source.id,
            source_quote=fact.get("source_quote"),
            evidence=fact.get("evidence"),
            status=FactStatus.UNVERIFIED,
            confidence=fact.get("confidence"),
            visibility=FactVisibility(fact.get("visibility") or "resume"),
        )
        session.add(row)
        created.append(row)
        existing.append(row)
    session.flush()
    for row in created:
        session.refresh(row)
    return {
        "source_id": str(source.id),
        "facts_found": len(found),
        "facts": [fact_out(r, result.kind) for r in created],
        "merged": len(found) - len(created),
        "warnings": warnings,
        "private_answers_suggested": suggested_answers(result.private_answers),
    }
