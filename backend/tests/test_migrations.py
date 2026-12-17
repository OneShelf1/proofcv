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
    }


def test_index_names_match_models(migration_sql, model_sql):
    assert set(INDEX_RE.findall(migration_sql)) == set(INDEX_RE.findall(model_sql))


def test_fk_delete_rules_match_models(migration_sql, model_sql):
    migration_rules = dict(ON_DELETE_RE.findall(migration_sql))
    model_rules = dict(ON_DELETE_RE.findall(model_sql))
    assert migration_rules == model_rules
    assert migration_rules["fk_facts_source_id_sources"] == "SET NULL (source_id)"


def test_downgrade_renders():
    buffer = io.StringIO()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), output_buffer=buffer)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.downgrade(cfg, "0001:base", sql=True)
    assert "DROP TABLE users" in buffer.getvalue()
