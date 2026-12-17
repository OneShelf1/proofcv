"""SQLAlchemy 2.0 models for ProofCV.

Privacy rules baked into the schema:
- Every user-owned row references ``users.id`` with ON DELETE CASCADE, so deleting the user
  row is the one-button delete.
- A row that points at another user-owned row carries ``user_id`` in a composite FK, so it can
  only point at rows of the same user.
- Contact details and private form answers are stored only as encrypted bytes (``*_enc``).
- Sources keep extracted text, never the uploaded file.
- ``ai_requests`` records cost and usage only: no prompt, response or personal data.
- Resumes are immutable: there is no ``updated_at``; a change creates a new row.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# --------------------------------------------------------------------------- enums


class SourceKind(enum.StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    LINKEDIN = "linkedin"
    GITHUB = "github"
    BRAINDUMP = "braindump"
    INTERVIEW = "interview"
    FORM = "form"


class FactType(enum.StrEnum):
    ROLE = "role"
    BULLET = "bullet"
    SKILL = "skill"
    EDUCATION = "education"
    PROJECT = "project"
    CERTIFICATION = "certification"
    AWARD = "award"
    LANGUAGE = "language"
    LINK = "link"


class FactStatus(enum.StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    REJECTED = "rejected"


class FactVisibility(enum.StrEnum):
    RESUME = "resume"
    PRIVATE = "private"


class Audience(enum.StrEnum):
    STARTUP = "startup"
    GCC = "gcc"
    MNC = "mnc"
    GOVERNMENT = "government"


class SuggestionStatus(enum.StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class InterviewStatus(enum.StrEnum):
    ACTIVE = "active"
    DONE = "done"
    ABANDONED = "abandoned"


def _pg_enum(enum_cls: type[enum.Enum], name: str) -> SAEnum:
    """Native Postgres enum that stores the lowercase values, not the Python member names."""
    return SAEnum(
        enum_cls,
        name=name,
        values_callable=lambda members: [m.value for m in members],
        validate_strings=True,
    )


# --------------------------------------------------------------------------- column helpers

# Partial dates: "YYYY", "YYYY-MM" or "YYYY-MM-DD". NULL end_date means "present".
PARTIAL_DATE_RE = r"^[0-9]{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12][0-9]|3[01]))?)?$"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=sql_text("gen_random_uuid()"),
    )


def _user_fk(*, primary_key: bool = False, nullable: bool = False) -> Mapped[Any]:
    return mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=primary_key,
        nullable=nullable,
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


# --------------------------------------------------------------------------- tables


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Keyed hash of the normalised email (lookup without storing the address in clear).
    email_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    # argon2id hash (app.security.passwords). NULL for a user with no web login.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # The login email, Fernet-encrypted. Kept apart from contacts.email_enc (the profile/PDF
    # email, which the candidate may change or clear) so the account email is never lost.
    email_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Bumped by password change / "log out everywhere"; session JWTs carry it as "sv" and are
    # rejected once it no longer matches.
    session_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    created_at: Mapped[datetime] = _created_at()
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_version: Mapped[str | None] = mapped_column(String(32))


class Contact(Base):
    """Contact details, encrypted at rest. Never sent to an AI provider."""

    __tablename__ = "contacts"

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    name_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    email_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    phone_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    city_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    links_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Bumped on every change; part of the PDF and profile ETags.
    contact_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=sql_text("1")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Source(Base):
    """Where facts came from. Holds extracted text only, never the uploaded file."""

    __tablename__ = "sources"
    __table_args__ = (
        Index("ix_sources_user_id", "user_id"),
        # Target of the composite (user_id, source_id) FK from facts.
        UniqueConstraint("user_id", "id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    kind: Mapped[SourceKind] = mapped_column(_pg_enum(SourceKind, "source_kind"), nullable=False)
    label: Mapped[str | None] = mapped_column(String(200))
    extracted_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Fact(Base):
    __tablename__ = "facts"
    __table_args__ = (
        Index("ix_facts_user_id_status", "user_id", "status"),
        Index("ix_facts_source_id", "source_id"),
        # Composite FK: a fact can only cite a source owned by the same user. Deleting the source
        # nulls source_id only (PG15+ column list); user_id is NOT NULL and must stay.
        ForeignKeyConstraint(
            ["user_id", "source_id"],
            ["sources.user_id", "sources.id"],
            name="fk_facts_source_id_sources",
            ondelete="SET NULL (source_id)",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        CheckConstraint(
            f"start_date IS NULL OR start_date ~ '{PARTIAL_DATE_RE}'", name="start_date_format"
        ),
        CheckConstraint(
            f"end_date IS NULL OR end_date ~ '{PARTIAL_DATE_RE}'", name="end_date_format"
        ),
        CheckConstraint(
            "(status = 'verified') = (verified_at IS NOT NULL)", name="verified_at_matches_status"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    type: Mapped[FactType] = mapped_column(_pg_enum(FactType, "fact_type"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    organization: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str | None] = mapped_column(String(200))
    start_date: Mapped[str | None] = mapped_column(String(10))
    end_date: Mapped[str | None] = mapped_column(String(10))
    # List of {"value": number, "unit": str}.
    metrics: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"), default=list
    )
    skills: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]"), default=list
    )
    source_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    source_quote: Mapped[str | None] = mapped_column(Text)
    # Source + exact quote, or "stated in interview on <date>".
    evidence: Mapped[str | None] = mapped_column(Text)
    status: Mapped[FactStatus] = mapped_column(
        _pg_enum(FactStatus, "fact_status"),
        nullable=False,
        default=FactStatus.UNVERIFIED,
        server_default=FactStatus.UNVERIFIED.value,
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    visibility: Mapped[FactVisibility] = mapped_column(
        _pg_enum(FactVisibility, "fact_visibility"),
        nullable=False,
        default=FactVisibility.RESUME,
        server_default=FactVisibility.RESUME.value,
    )
    created_at: Mapped[datetime] = _created_at()
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProfileVersion(Base):
    """A frozen set of verified fact IDs that resumes are built from."""

    __tablename__ = "profile_versions"
    __table_args__ = (UniqueConstraint("user_id", "version"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fact_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(PGUUID(as_uuid=True)), nullable=False, server_default=sql_text("'{}'::uuid[]")
    )
    created_at: Mapped[datetime] = _created_at()


class Resume(Base):
    """Immutable: a change creates a new resume row (no updated_at)."""

    __tablename__ = "resumes"
    __table_args__ = (
        Index("ix_resumes_user_id", "user_id"),
        # Per-key daily quota: count a key's resumes since the start of the UTC day.
        Index("ix_resumes_api_key_id_created_at", "api_key_id", "created_at"),
        # Composite FK: a resume can only record a key of the same user. Deleting (not revoking)
        # the key nulls api_key_id only; the immutable resume stays.
        ForeignKeyConstraint(
            ["user_id", "api_key_id"],
            ["api_keys.user_id", "api_keys.id"],
            name="fk_resumes_api_key_id_api_keys",
            ondelete="SET NULL (api_key_id)",
        ),
        ForeignKeyConstraint(
            ["user_id", "profile_version"],
            ["profile_versions.user_id", "profile_versions.version"],
            name="fk_resumes_profile_version_profile_versions",
            # Resumes are immutable, so deleting one profile version must not delete its resumes.
            # NO ACTION is checked at the end of the statement, so deleting the user (which
            # cascades to both tables) still works.
            ondelete="NO ACTION",
        ),
        CheckConstraint("page_count IS NULL OR page_count >= 1", name="page_count_positive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    job_ref: Mapped[str | None] = mapped_column(String(500))
    audience: Mapped[Audience] = mapped_column(
        _pg_enum(Audience, "resume_audience"), nullable=False
    )
    template: Mapped[str] = mapped_column(String(64), nullable=False)
    # [{"heading": str, "bullets": [{"text": str, "fact_ids": [uuid, ...]}]}]
    sections: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    # {"text": str, "fact_ids": [uuid, ...]} or NULL (dropped by the honesty checks, or
    # AI_PROVIDER=none). Never rewritten to fill the slot.
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    honesty_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # {"covered": [str], "missing": [str], "score": number}, computed by code. The contract's
    # KeywordCoverage is only {covered, missing} (additionalProperties: false): the API must drop
    # "score" and emit {"covered": [], "missing": []} for NULL.
    keyword_coverage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    gaps: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"), default=list
    )
    page_count: Mapped[int | None] = mapped_column(Integer)
    # Template/renderer version, part of the PDF ETag.
    pdf_template_version: Mapped[str | None] = mapped_column(String(32))
    # The API key that created the resume (NULL for the web app). The daily quota itself is
    # counted in resume_quota (attempts, including failed ones), not from this column.
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    created_at: Mapped[datetime] = _created_at()


class FormAnswers(Base):
    """Private form answers (CTC, notice period...). Encrypted; never on a resume."""

    __tablename__ = "form_answers"

    user_id: Mapped[uuid.UUID] = _user_fk(primary_key=True)
    notice_period_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    current_ctc_lpa_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    expected_ctc_lpa_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    preferred_cities_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    relocation_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    work_authorization_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ApiKey(Base):
    """Scoped, hashed, revocable API keys. Only the hash and a display prefix are stored."""

    __tablename__ = "api_keys"
    __table_args__ = (
        Index("ix_api_keys_user_id", "user_id"),
        # Target of the composite (user_id, api_key_id) FK from resumes.
        UniqueConstraint("user_id", "id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sql_text("'{}'::text[]"), default=list
    )
    created_at: Mapped[datetime] = _created_at()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Suggestion(Base):
    """A fact proposed by another app; pending until the candidate accepts it."""

    __tablename__ = "suggestions"
    __table_args__ = (Index("ix_suggestions_user_id_status", "user_id", "status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    from_app: Mapped[str] = mapped_column(String(64), nullable=False)
    proposed_fact: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[SuggestionStatus] = mapped_column(
        _pg_enum(SuggestionStatus, "suggestion_status"),
        nullable=False,
        default=SuggestionStatus.PENDING,
        server_default=SuggestionStatus.PENDING.value,
    )
    created_at: Mapped[datetime] = _created_at()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AIRequest(Base):
    """Usage and cost log for AI calls. Deliberately has no prompt/response/personal columns."""

    __tablename__ = "ai_requests"
    __table_args__ = (
        Index("ix_ai_requests_user_id", "user_id"),
        Index("ix_ai_requests_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID | None] = _user_fk(nullable=True)
    purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=sql_text("0")
    )
    created_at: Mapped[datetime] = _created_at()


class ResumeQuota(Base):
    """Per-key, per-UTC-day count of ``POST /resumes`` attempts that reached tailoring.

    Counts every attempt whatever the outcome (201, 422 honesty_check_failed, 500), as the
    contract says. Incremented atomically by ``app.security.ratelimit.reserve_daily_resume``.
    """

    __tablename__ = "resume_quota"
    __table_args__ = (
        # Composite FK: the row can only name a key of the same user; deleting the key drops it.
        ForeignKeyConstraint(
            ["user_id", "api_key_id"],
            ["api_keys.user_id", "api_keys.id"],
            name="fk_resume_quota_api_key_id_api_keys",
            ondelete="CASCADE",
        ),
        Index("ix_resume_quota_user_id", "user_id"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    )

    api_key_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    user_id: Mapped[uuid.UUID] = _user_fk()
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))


class InterviewSession(Base):
    """One interview about a few facts.

    ``state`` holds messages and proposals, never contact data. Nothing in the schema enforces
    either rule below; the interview module must:
    - keep only fact ids owned by ``user_id`` in ``target_fact_ids`` (a uuid[] cannot carry a
      FK), and
    - pass all state text through ``redact_contacts`` + ``assert_no_contact_data`` before it is
      stored or sent to a provider.
    """

    __tablename__ = "interview_sessions"
    __table_args__ = (Index("ix_interview_sessions_user_id_status", "user_id", "status"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    target_fact_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(PGUUID(as_uuid=True)),
        nullable=False,
        server_default=sql_text("'{}'::uuid[]"),
        default=list,
    )
    state: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'{}'::jsonb"), default=dict
    )
    status: Mapped[InterviewStatus] = mapped_column(
        _pg_enum(InterviewStatus, "interview_status"),
        nullable=False,
        default=InterviewStatus.ACTIVE,
        server_default=InterviewStatus.ACTIVE.value,
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


USER_OWNED_TABLES = (
    "contacts",
    "sources",
    "facts",
    "profile_versions",
    "resumes",
    "form_answers",
    "api_keys",
    "suggestions",
    "ai_requests",
    "interview_sessions",
    "resume_quota",
)
