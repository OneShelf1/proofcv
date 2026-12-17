"""The public ``Profile`` (``openapi.yaml``): the candidate's verified, resume-visible facts.

With ``include_contact`` (an API key with ``contact:read``) the ``contact`` object is present.
Without it, ``contact`` is omitted and every string in the body passes through the contact
redactor (:func:`app.ai.redact.redact_value`), so no known name, phone, email or profile URL
appears anywhere (CLAUDE.md rule 5).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.redact import redact_value
from app.db.models import Fact, FactStatus, FactType, FactVisibility, ProfileVersion, User
from app.privacy.export import contact_view, iso
from app.security.contacts import load_contact
from app.services.facts import fact_out
from app.tailor.builder import employment_months
from app.tailor.profile import current_profile_version

PUBLIC_FACT_KEYS = (
    "id",
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
    "evidence",
    "status",
    "confidence",
    "created_at",
    "verified_at",
)
FRESHER_MONTHS = 36
_GROUPS = {
    "skill_facts": "skill",
    "experience": "role",
    "bullets": "bullet",
    "education": "education",
    "projects": "project",
    "certifications": "certification",
    "awards": "award",
    "languages": "language",
}


def public_fact(fact: dict[str, Any]) -> dict[str, Any]:
    """The public contract's ``Fact`` (no visibility / source_id / replaces_fact_id)."""
    return {key: fact[key] for key in PUBLIC_FACT_KEYS}


def verified_facts(session: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(Fact).where(
            Fact.user_id == user_id,
            Fact.status == FactStatus.VERIFIED,
            Fact.visibility == FactVisibility.RESUME,
            Fact.type != FactType.LINK,
        )
    )
    return [fact_out(r) for r in rows]


def _newest_first(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        facts, key=lambda f: (f.get("start_date") or "", f.get("created_at") or ""), reverse=True
    )


def build_profile(
    session: Session,
    user_id: uuid.UUID,
    *,
    include_contact: bool,
    today: date | None = None,
) -> dict[str, Any]:
    """The contract ``Profile``. Flushes a new profile version if the verified set changed."""
    version = current_profile_version(session, user_id)
    facts = verified_facts(session, user_id)
    groups: dict[str, list[dict[str, Any]]] = {}
    for key, ftype in _GROUPS.items():
        groups[key] = _newest_first([f for f in facts if f["type"] == ftype])

    skills: list[str] = []
    seen: set[str] = set()
    for fact in groups["skill_facts"]:
        names = [fact["text"]]
        for name in names:
            if name.casefold() not in seen:
                seen.add(name.casefold())
                skills.append(name)
    for fact in facts:
        for name in fact["skills"]:
            if name.casefold() not in seen:
                seen.add(name.casefold())
                skills.append(name)

    roles = groups["experience"]
    months = employment_months(roles, today or datetime.now(UTC).date()) if roles else 0
    latest = roles[0] if roles else None
    headline = None
    if latest is not None:
        parts = [p for p in (latest.get("title"), latest.get("organization")) if p]
        headline = ", ".join(parts) or None

    updated = session.scalar(
        select(func.max(ProfileVersion.created_at)).where(ProfileVersion.user_id == user_id)
    )
    if updated is None:
        user = session.get(User, user_id)
        updated = user.created_at if user is not None else datetime.now(UTC)

    profile: dict[str, Any] = {
        "profile_version": version,
        "updated_at": iso(updated),
        "headline": headline,
        "experience_level": "fresher" if months < FRESHER_MONTHS else "experienced",
        "total_experience_months": int(months),
        "skills": skills,
        **{key: [public_fact(f) for f in value] for key, value in groups.items()},
    }
    contact = load_contact(session, user_id)
    if include_contact:
        view = contact_view(contact)
        if view is not None:
            profile["contact"] = view
        return profile
    return redact_value(profile, contact)
