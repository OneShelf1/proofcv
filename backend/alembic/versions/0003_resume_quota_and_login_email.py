"""Resume attempt quota, login email apart from the contact record, session versions.

- resume_quota: per-key, per-UTC-day count of POST /resumes attempts that reached tailoring
  (the contract counts 201, 422 and 500 alike). Incremented with one conditional upsert, so
  concurrent requests cannot exceed the limit.
- users.email_enc: the login email, encrypted, so a later save_contact cannot lose it.
  Backfilled from contacts.email_enc (same Fernet key, bytes copied as is).
- users.session_version: session JWTs carry it; bumping it revokes every session.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Names are wrapped in op.f() so target_metadata's naming convention is not applied twice.


def upgrade() -> None:
    op.add_column("users", sa.Column("email_enc", sa.LargeBinary(), nullable=True))
    op.add_column(
        "users",
        sa.Column("session_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.execute(
        "UPDATE users SET email_enc = contacts.email_enc FROM contacts "
        "WHERE contacts.user_id = users.id AND users.email_enc IS NULL "
        "AND contacts.email_enc IS NOT NULL"
    )

    op.create_table(
        "resume_quota",
        sa.Column("api_key_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "users.id", ondelete="CASCADE", name=op.f("fk_resume_quota_user_id_users")
            ),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.PrimaryKeyConstraint("api_key_id", "day", name=op.f("pk_resume_quota")),
        sa.ForeignKeyConstraint(
            ["user_id", "api_key_id"],
            ["api_keys.user_id", "api_keys.id"],
            name=op.f("fk_resume_quota_api_key_id_api_keys"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_resume_quota_attempts_non_negative")),
    )
    op.create_index("ix_resume_quota_user_id", "resume_quota", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_resume_quota_user_id", table_name="resume_quota")
    op.drop_table("resume_quota")
    op.drop_column("users", "session_version")
    op.drop_column("users", "email_enc")
