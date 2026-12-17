"""Profile versions: frozen sets of the verified, resume-visible fact ids that resumes cite."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Fact, FactStatus, FactVisibility, ProfileVersion

_MAX_ATTEMPTS = 5


def verified_fact_ids(session: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids of the candidate's verified facts with visibility ``resume``, sorted."""
    ids = session.scalars(
        select(Fact.id).where(
            Fact.user_id == user_id,
            Fact.status == FactStatus.VERIFIED,
            Fact.visibility == FactVisibility.RESUME,
        )
    )
    return sorted(ids, key=lambda value: value.hex)


def latest_profile_version(session: Session, user_id: uuid.UUID) -> ProfileVersion | None:
    return session.scalars(
        select(ProfileVersion)
        .where(ProfileVersion.user_id == user_id)
        .order_by(ProfileVersion.version.desc())
        .limit(1)
    ).first()


def snapshot_fact_ids(session: Session, user_id: uuid.UUID, version: int) -> list[uuid.UUID]:
    """The fact ids frozen in one profile version (empty if the version does not exist)."""
    row = session.scalars(
        select(ProfileVersion).where(
            ProfileVersion.user_id == user_id, ProfileVersion.version == version
        )
    ).first()
    return list(row.fact_ids) if row is not None else []


def current_profile_version(session: Session, user_id: uuid.UUID) -> int:
    """The version whose snapshot equals today's verified, resume-visible fact ids.

    When the latest snapshot differs (a fact was verified, edited into or out of the resume
    set, rejected or deleted), a new ``profile_versions`` row is added with version latest + 1.
    A candidate with no verified facts and no snapshot yet is version 0 (no row is added).
    Flushes only; the caller commits. Safe against a concurrent writer: a clash on the unique
    (user_id, version) key is retried inside a savepoint.
    """
    if isinstance(user_id, str):
        user_id = uuid.UUID(user_id)
    for _ in range(_MAX_ATTEMPTS):
        current = verified_fact_ids(session, user_id)
        latest = latest_profile_version(session, user_id)
        if latest is None and not current:
            return 0
        if latest is not None and set(latest.fact_ids) == set(current):
            return latest.version
        version = (latest.version if latest is not None else 0) + 1
        try:
            with session.begin_nested():
                session.add(ProfileVersion(user_id=user_id, version=version, fact_ids=current))
                session.flush()
        except IntegrityError:
            continue  # another writer took this version number: read again
        return version
    raise RuntimeError("could not record a profile version")
