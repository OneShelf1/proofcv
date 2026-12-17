"""Initial schema: users, contacts, sources, facts, profile versions, resumes, form answers,
API keys, suggestions, AI request log.

Revision ID: 0001
Revises:
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PARTIAL_DATE_RE = r"^[0-9]{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12][0-9]|3[01]))?)?$"

# Native enums, created explicitly (create_type=False stops create_table creating them again).
ENUMS = {
    "source_kind": ("pdf", "docx", "linkedin", "github", "braindump", "interview", "form"),
    "fact_type": (
        "role",
        "bullet",
        "skill",
        "education",
        "project",
        "certification",
        "award",
        "language",
        "link",
    ),
    "fact_status": ("unverified", "verified", "rejected"),
    "fact_visibility": ("resume", "private"),
    "resume_audience": ("startup", "gcc", "mnc", "government"),
    "suggestion_status": ("pending", "accepted", "rejected"),
}


# Every constraint name below is wrapped in op.f(): target_metadata's naming convention would
# otherwise be applied again ("ck_%(table_name)s_%(constraint_name)s" turns "ck_facts_x" into
# "ck_facts_ck_facts_x"). tests/test_migrations.py checks the names match the models.


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


def _uuid_pk() -> sa.Column:
    return sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    )


def _user_fk(table: str, *, primary_key: bool = False, nullable: bool = False) -> sa.Column:
    return sa.Column(
        "user_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE", name=op.f(f"fk_{table}_user_id_users")),
        primary_key=primary_key,
        nullable=nullable,
    )


def _ts(name: str, *, nullable: bool = True, default_now: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if default_now else None,
    )


def _enc(name: str) -> sa.Column:
    return sa.Column(name, sa.LargeBinary(), nullable=True)


def upgrade() -> None:
    bind = op.get_bind()
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(bind, checkfirst=False)

    op.create_table(
        "users",
        _uuid_pk(),
        sa.Column("email_hash", sa.String(128), nullable=False),
        _ts("created_at", nullable=False, default_now=True),
        _ts("consent_at"),
        sa.Column("consent_version", sa.String(32), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email_hash", name=op.f("uq_users_email_hash")),
    )

    op.create_table(
        "contacts",
        _user_fk("contacts", primary_key=True),
        _enc("name_enc"),
        _enc("email_enc"),
        _enc("phone_enc"),
        _enc("city_enc"),
        _enc("links_enc"),
        _ts("updated_at", nullable=False, default_now=True),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_contacts")),
    )

    op.create_table(
        "sources",
        _uuid_pk(),
        _user_fk("sources"),
        sa.Column("kind", _enum("source_kind"), nullable=False),
        sa.Column("label", sa.String(200), nullable=True),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sources")),
        # Target of the composite (user_id, source_id) FK from facts.
        sa.UniqueConstraint("user_id", "id", name=op.f("uq_sources_user_id_id")),
    )
    op.create_index("ix_sources_user_id", "sources", ["user_id"])

    op.create_table(
        "facts",
        _uuid_pk(),
        _user_fk("facts"),
        sa.Column("type", _enum("fact_type"), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("organization", sa.String(200), nullable=True),
        sa.Column("title", sa.String(200), nullable=True),
        sa.Column("start_date", sa.String(10), nullable=True),
        sa.Column("end_date", sa.String(10), nullable=True),
        sa.Column(
            "metrics",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "skills",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_quote", sa.Text(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("status", _enum("fact_status"), nullable=False, server_default="unverified"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("visibility", _enum("fact_visibility"), nullable=False, server_default="resume"),
        _ts("created_at", nullable=False, default_now=True),
        _ts("verified_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_facts")),
        # A fact can only cite a source of the same user. Deleting the source nulls source_id
        # only (PG15+ column list); user_id is NOT NULL and must stay.
        sa.ForeignKeyConstraint(
            ["user_id", "source_id"],
            ["sources.user_id", "sources.id"],
            name=op.f("fk_facts_source_id_sources"),
            ondelete="SET NULL (source_id)",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_facts_confidence_range"),
        ),
        sa.CheckConstraint(
            f"start_date IS NULL OR start_date ~ '{PARTIAL_DATE_RE}'",
            name=op.f("ck_facts_start_date_format"),
        ),
        sa.CheckConstraint(
            f"end_date IS NULL OR end_date ~ '{PARTIAL_DATE_RE}'",
            name=op.f("ck_facts_end_date_format"),
        ),
        sa.CheckConstraint(
            "(status = 'verified') = (verified_at IS NOT NULL)",
            name=op.f("ck_facts_verified_at_matches_status"),
        ),
    )
    op.create_index("ix_facts_user_id_status", "facts", ["user_id", "status"])
    op.create_index("ix_facts_source_id", "facts", ["source_id"])

    op.create_table(
        "profile_versions",
        _uuid_pk(),
        _user_fk("profile_versions"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "fact_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        _ts("created_at", nullable=False, default_now=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_versions")),
        sa.UniqueConstraint("user_id", "version", name=op.f("uq_profile_versions_user_id_version")),
    )

    op.create_table(
        "resumes",
        _uuid_pk(),
        _user_fk("resumes"),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("job_ref", sa.String(500), nullable=True),
        sa.Column("audience", _enum("resume_audience"), nullable=False),
        sa.Column("template", sa.String(64), nullable=False),
        sa.Column("sections", postgresql.JSONB(), nullable=False),
        sa.Column("honesty_report", postgresql.JSONB(), nullable=False),
        sa.Column("keyword_coverage", sa.Float(), nullable=True),
        sa.Column(
            "gaps", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("page_count", sa.Integer(), nullable=True),
        _ts("created_at", nullable=False, default_now=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resumes")),
        sa.ForeignKeyConstraint(
            ["user_id", "profile_version"],
            ["profile_versions.user_id", "profile_versions.version"],
            name=op.f("fk_resumes_profile_version_profile_versions"),
            # Resumes are immutable: deleting a profile version must not delete its resumes.
            # NO ACTION is checked at statement end, so deleting the user still cascades.
            ondelete="NO ACTION",
        ),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count >= 1", name=op.f("ck_resumes_page_count_positive")
        ),
    )
    op.create_index("ix_resumes_user_id", "resumes", ["user_id"])

    op.create_table(
        "form_answers",
        _user_fk("form_answers", primary_key=True),
        _enc("notice_period_enc"),
        _enc("current_ctc_lpa_enc"),
        _enc("expected_ctc_lpa_enc"),
        _enc("preferred_cities_enc"),
        _enc("relocation_enc"),
        _enc("work_authorization_enc"),
        _ts("updated_at", nullable=False, default_now=True),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_form_answers")),
    )

    op.create_table(
        "api_keys",
        _uuid_pk(),
        _user_fk("api_keys"),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("key_hash", sa.String(128), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column(
            "scopes",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        _ts("created_at", nullable=False, default_now=True),
        _ts("last_used_at"),
        _ts("revoked_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
    )
    op.create_index("ix_api_keys_user_id", "api_keys", ["user_id"])

    op.create_table(
        "suggestions",
        _uuid_pk(),
        _user_fk("suggestions"),
        sa.Column("from_app", sa.String(64), nullable=False),
        sa.Column("proposed_fact", postgresql.JSONB(), nullable=False),
        sa.Column("status", _enum("suggestion_status"), nullable=False, server_default="pending"),
        _ts("created_at", nullable=False, default_now=True),
        _ts("decided_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suggestions")),
    )
    op.create_index("ix_suggestions_user_id_status", "suggestions", ["user_id", "status"])

    op.create_table(
        "ai_requests",
        _uuid_pk(),
        _user_fk("ai_requests", nullable=True),
        sa.Column("purpose", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        _ts("created_at", nullable=False, default_now=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_requests")),
    )
    op.create_index("ix_ai_requests_user_id", "ai_requests", ["user_id"])
    op.create_index("ix_ai_requests_created_at", "ai_requests", ["created_at"])


def downgrade() -> None:
    for table in (
        "ai_requests",
        "suggestions",
        "api_keys",
        "form_answers",
        "resumes",
        "profile_versions",
        "facts",
        "sources",
        "contacts",
        "users",
    ):
        op.drop_table(table)  # indexes and constraints go with the table

    bind = op.get_bind()
    for name in reversed(ENUMS):
        postgresql.ENUM(name=name).drop(bind, checkfirst=True)
