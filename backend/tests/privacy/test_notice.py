"""PRIVACY_FIELDS must match the real schema: every stored column, with a reason."""

from __future__ import annotations

import json

from sqlalchemy import LargeBinary

from app.ai.base import _FACT_FIELDS_FOR_AI
from app.db.base import Base
from app.db.models import USER_OWNED_TABLES
from app.privacy import notice
from app.privacy.notice import PRIVACY_FIELDS, USER_TABLES, privacy_fields_json


def _listed() -> set[tuple[str, str]]:
    return {(f.table, f.column) for f in PRIVACY_FIELDS}


def test_every_column_of_every_user_owned_table_is_listed():
    for name in USER_TABLES:
        table = Base.metadata.tables[name]
        for column in table.columns:
            assert (name, column.name) in _listed(), f"{name}.{column.name} missing from notice"


def test_nothing_listed_that_is_not_stored():
    real = {
        (name, column.name) for name in USER_TABLES for column in Base.metadata.tables[name].columns
    }
    assert _listed() == real
    assert len(PRIVACY_FIELDS) == len(real)  # no duplicates
    # Every hand-written reason belongs to a real column (no stale notice entries).
    assert set(notice._WHY) <= real


def test_user_tables_cover_every_table_that_references_users():
    """A new table with a users FK must be added to USER_OWNED_TABLES (and so to the notice,
    the export and the delete check)."""
    referencing = {
        table.name
        for table in Base.metadata.tables.values()
        if any(fk.column.table.name == "users" for fk in table.foreign_keys)
    }
    assert referencing <= set(USER_OWNED_TABLES)
    assert set(USER_TABLES) == {"users", *USER_OWNED_TABLES}


def test_every_field_says_why_it_is_kept():
    missing = [f"{f.table}.{f.column}" for f in PRIVACY_FIELDS if not f.why]
    assert missing == []


def test_encrypted_flag_matches_column_type_and_name():
    for field in PRIVACY_FIELDS:
        column = Base.metadata.tables[field.table].c[field.column]
        assert field.encrypted == isinstance(column.type, LargeBinary)
        assert field.encrypted == field.column.endswith("_enc"), field


def test_contact_details_and_answers_are_encrypted_and_never_sent_to_ai():
    for field in PRIVACY_FIELDS:
        if field.table in ("contacts", "form_answers") and field.column.endswith("_enc"):
            assert field.encrypted
        if field.table in ("contacts", "form_answers", "users", "api_keys"):
            assert not field.sent_to_ai, field
        if field.encrypted or field.hashed:
            assert not field.sent_to_ai, field


def test_sent_to_ai_matches_the_ai_layer():
    """Sanity check of the constants; the real check against the provider payloads is in
    test_notice_ai_payloads.py."""
    fact_fields = {f.column for f in PRIVACY_FIELDS if f.table == "facts" and f.sent_to_ai}
    assert fact_fields == set(_FACT_FIELDS_FOR_AI)
    # The fact fields the AI layer sends are real columns.
    assert set(_FACT_FIELDS_FOR_AI) <= set(Base.metadata.tables["facts"].c.keys())
    others = {(f.table, f.column) for f in PRIVACY_FIELDS if f.sent_to_ai and f.table != "facts"}
    assert others == {
        ("sources", "extracted_text"),
        ("interview_sessions", "state"),
        ("resumes", "sections"),  # AI-written, then read by the AI judge
        ("resumes", "summary"),
    }
    # Evidence, status and the exact source quote never go to a provider.
    for column in ("evidence", "source_quote", "status", "verified_at", "user_id"):
        assert not next(
            f for f in PRIVACY_FIELDS if f.table == "facts" and f.column == column
        ).sent_to_ai


def test_hashes_are_never_exported_and_ai_usage_is_counts_only():
    by_key = {(f.table, f.column): f for f in PRIVACY_FIELDS}
    assert by_key[("users", "password_hash")].export == "never"
    assert by_key[("api_keys", "key_hash")].export == "never"
    assert by_key[("users", "password_hash")].hashed
    assert by_key[("users", "email_hash")].export == "full"
    assert {f.export for f in PRIVACY_FIELDS if f.table == "ai_requests"} == {"count_only"}
    never = {(f.table, f.column) for f in PRIVACY_FIELDS if f.export == "never"}
    assert never == {("users", "password_hash"), ("api_keys", "key_hash")}


def test_privacy_fields_json_is_machine_readable():
    data = privacy_fields_json()
    assert json.loads(json.dumps(data)) == data
    assert set(data[0]) == {
        "table",
        "column",
        "sql_type",
        "why",
        "encrypted",
        "hashed",
        "sent_to_ai",
        "export",
    }
