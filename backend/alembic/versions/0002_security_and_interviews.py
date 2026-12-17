"""Security and interviews: password hashes, contact versions, resume summary / coverage /
per-key quota / template version, and interview sessions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INTERVIEW_STATUS = ("active", "done", "abandoned")

# Names are wrapped in op.f() so target_metadata's naming convention is not applied twice
# (see 0001 and tests/test_migrations.py).


def upgrade() -> None:
    bind = op.get_bind()

    # users: argon2id password hash for the web login.
    op.add_column("users", sa.Column("password_hash", sa.String(255), nullable=True))

    # contacts: bumped on every change (PDF and profile ETags).
    op.add_column(
        "contacts",
        sa.Column("contact_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )

    # api_keys: target of the composite (user_id, api_key_id) FK from resumes.
    op.create_unique_constraint(op.f("uq_api_keys_user_id_id"), "api_keys", ["user_id", "id"])

    # resumes
    op.add_column("resumes", sa.Column("summary", postgresql.JSONB(), nullable=True))
    op.alter_column(
        "resumes",
        "keyword_coverage",
        existing_type=sa.Float(),
        type_=postgresql.JSONB(),
        existing_nullable=True,
        # Keep an old score, with empty keyword lists; NULL stays NULL.
        postgresql_using=(
            "CASE WHEN keyword_coverage IS NULL THEN NULL ELSE jsonb_build_object("
            "'covered', '[]'::jsonb, 'missing', '[]'::jsonb, 'score', keyword_coverage) END"
        ),
    )
    op.add_column("resumes", sa.Column("pdf_template_version", sa.String(32), nullable=True))
    op.add_column("resumes", sa.Column("api_key_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        op.f("fk_resumes_api_key_id_api_keys"),
        "resumes",
        "api_keys",
        ["user_id", "api_key_id"],
        ["user_id", "id"],
        # Deleting a key nulls api_key_id only (PG15+ column list); the immutable resume stays.
        ondelete="SET NULL (api_key_id)",
    )
    op.create_index("ix_resumes_api_key_id_created_at", "resumes", ["api_key_id", "created_at"])

    # interview_sessions
    postgresql.ENUM(*INTERVIEW_STATUS, name="interview_status").create(bind, checkfirst=False)
    op.create_table(
        "interview_sessions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "users.id",
                ondelete="CASCADE",
                name=op.f("fk_interview_sessions_user_id_users"),
            ),
            nullable=False,
        ),
        sa.Column(
            "target_fact_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column(
            "state", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "status",
            postgresql.ENUM(*INTERVIEW_STATUS, name="interview_status", create_type=False),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interview_sessions")),
    )
    op.create_index(
        "ix_interview_sessions_user_id_status", "interview_sessions", ["user_id", "status"]
    )


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_table("interview_sessions")
    postgresql.ENUM(name="interview_status").drop(bind, checkfirst=True)

    op.drop_index("ix_resumes_api_key_id_created_at", table_name="resumes")
    op.drop_constraint(op.f("fk_resumes_api_key_id_api_keys"), "resumes", type_="foreignkey")
    op.drop_column("resumes", "api_key_id")
    op.drop_column("resumes", "pdf_template_version")
    op.alter_column(
        "resumes",
        "keyword_coverage",
        existing_type=postgresql.JSONB(),
        type_=sa.Float(),
        existing_nullable=True,
        postgresql_using="(keyword_coverage ->> 'score')::double precision",
    )
    op.drop_column("resumes", "summary")

    op.drop_constraint(op.f("uq_api_keys_user_id_id"), "api_keys", type_="unique")
    op.drop_column("contacts", "contact_version")
    op.drop_column("users", "password_hash")
