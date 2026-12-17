"""The hand-written migration must produce the same constraint and index names as the models.

``alembic check`` does not compare CHECK constraints, and target_metadata's naming convention
can silently rename constraints in a migration, so this renders the offline SQL (no database
needed) and compares names with the DDL the models compile to.
"""

import io
import re

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.config import BACKEND_DIR
from app.db import models  # noqa: F401  (registers tables)
from app.db.base import Base

CONSTRAINT_RE = re.compile(r"CONSTRAINT (\w+) (CHECK|UNIQUE|PRIMARY KEY|FOREIGN KEY)")
INDEX_RE = re.compile(r"CREATE (?:UNIQUE )?INDEX (\w+)")
ON_DELETE_RE = re.compile(r"CONSTRAINT (\w+) FOREIGN KEY.*?ON DELETE ([A-Z ]+(?:\(\w+\))?)")


def _offline_sql(*args: str) -> str:
    buffer = io.StringIO()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), output_buffer=buffer)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(cfg, *args, sql=True)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def migration_sql() -> str:
    return _offline_sql("head")


@pytest.fixture(scope="module")
def model_sql() -> str:
    dialect = postgresql.dialect()
    parts = []
    for table in Base.metadata.sorted_tables:
        parts.append(str(CreateTable(table).compile(dialect=dialect)))
        parts.extend(str(CreateIndex(ix).compile(dialect=dialect)) for ix in table.indexes)
    return "\n".join(parts)


def _constraints(sql: str) -> set[tuple[str, str]]:
    # alembic_version is Alembic's own bookkeeping table, not part of the models.
    return {c for c in CONSTRAINT_RE.findall(sql) if c[0] != "alembic_version_pkc"}


def test_constraint_names_match_models(migration_sql, model_sql):
    assert _constraints(migration_sql) == _constraints(model_sql)


def test_check_constraint_names_are_not_doubled(migration_sql):
    checks = {name for name, kind in _constraints(migration_sql) if kind == "CHECK"}
    assert checks == {
        "ck_facts_confidence_range",
        "ck_facts_start_date_format",
        "ck_facts_end_date_format",
        "ck_facts_verified_at_matches_status",
        "ck_resumes_page_count_positive",
        "ck_resume_quota_attempts_non_negative",
    }


def test_index_names_match_models(migration_sql, model_sql):
    assert set(INDEX_RE.findall(migration_sql)) == set(INDEX_RE.findall(model_sql))


def test_fk_delete_rules_match_models(migration_sql, model_sql):
    migration_rules = dict(ON_DELETE_RE.findall(migration_sql))
    model_rules = dict(ON_DELETE_RE.findall(model_sql))
    assert migration_rules == model_rules
    assert migration_rules["fk_facts_source_id_sources"] == "SET NULL (source_id)"
    assert migration_rules["fk_resumes_api_key_id_api_keys"] == "SET NULL (api_key_id)"
    assert migration_rules["fk_resume_quota_api_key_id_api_keys"] == "CASCADE"
    assert migration_rules["fk_resume_quota_user_id_users"] == "CASCADE"


def test_migration_0002_changes_columns_in_place():
    sql = _offline_sql("0001:0002")
    assert "ALTER TABLE users ADD COLUMN password_hash VARCHAR(255)" in sql
    assert "ALTER TABLE contacts ADD COLUMN contact_version INTEGER DEFAULT 1 NOT NULL" in sql
    # The Float score is kept inside the new JSONB value, not thrown away.
    assert "ALTER COLUMN keyword_coverage TYPE JSONB USING CASE" in sql
    assert "CREATE TYPE interview_status AS ENUM ('active', 'done', 'abandoned')" in sql
    assert "CREATE TABLE interview_sessions" in sql


def test_downgrade_renders():
    buffer = io.StringIO()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), output_buffer=buffer)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.downgrade(cfg, "0001:base", sql=True)
    assert "DROP TABLE users" in buffer.getvalue()


def test_downgrade_0002_renders():
    buffer = io.StringIO()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), output_buffer=buffer)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.downgrade(cfg, "0002:0001", sql=True)
    sql = buffer.getvalue()
    assert "DROP TABLE interview_sessions" in sql
    assert "DROP TYPE interview_status" in sql
    assert "ALTER TABLE users DROP COLUMN password_hash" in sql


def test_migration_0003_adds_quota_and_login_email():
    sql = _offline_sql("0002:0003")
    assert "ALTER TABLE users ADD COLUMN email_enc BYTEA" in sql
    assert "ALTER TABLE users ADD COLUMN session_version INTEGER DEFAULT 0 NOT NULL" in sql
    # Existing users keep their login email (copied from the contact record).
    assert "UPDATE users SET email_enc = contacts.email_enc FROM contacts" in sql
    assert "CREATE TABLE resume_quota" in sql


def test_downgrade_0003_renders():
    buffer = io.StringIO()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), output_buffer=buffer)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.downgrade(cfg, "0003:0002", sql=True)
    sql = buffer.getvalue()
    assert "DROP TABLE resume_quota" in sql
    assert "ALTER TABLE users DROP COLUMN email_enc" in sql
