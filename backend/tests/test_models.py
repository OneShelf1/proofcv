from sqlalchemy import Enum, LargeBinary, String, Text

from app.db import models  # noqa: F401  (registers tables)
from app.db.base import Base
from app.db.models import USER_OWNED_TABLES

EXPECTED_TABLES = {
    "users",
    "contacts",
    "sources",
    "facts",
    "profile_versions",
    "resumes",
    "form_answers",
    "api_keys",
    "suggestions",
    "ai_requests",
}

tables = Base.metadata.tables


def test_all_tables_registered():
    assert set(tables) == EXPECTED_TABLES


def test_every_user_owned_table_cascades_from_users():
    assert set(USER_OWNED_TABLES) == EXPECTED_TABLES - {"users"}
    for name in USER_OWNED_TABLES:
        table = tables[name]
        user_fks = [fk for fk in table.foreign_keys if fk.column.table.name == "users"]
        assert user_fks, f"{name} has no FK to users"
        for fk in user_fks:
            assert fk.parent.name == "user_id", name
            assert fk.column.name == "id", name
            assert fk.ondelete == "CASCADE", f"{name}.{fk.parent.name} must cascade"


# FKs between two user-owned tables. Each includes user_id, so it cannot cross users, and each
# target also cascades from users, so deleting the user still removes everything.
EXPECTED_INNER_FKS = {
    "fk_facts_source_id_sources": "SET NULL (source_id)",
    # Resumes are immutable: deleting one profile version must not delete its resumes.
    "fk_resumes_profile_version_profile_versions": "NO ACTION",
}


def test_fk_delete_rules():
    for table in tables.values():
        for constraint in table.foreign_key_constraints:
            if constraint.referred_table.name == "users":
                assert constraint.ondelete == "CASCADE", constraint.name
            else:
                assert constraint.ondelete == EXPECTED_INNER_FKS[constraint.name], constraint.name


def test_inner_fks_are_scoped_to_the_same_user():
    for table in tables.values():
        for constraint in table.foreign_key_constraints:
            if constraint.referred_table.name == "users":
                continue
            pairs = {(fk.parent.name, fk.column.name) for fk in constraint.elements}
            assert ("user_id", "user_id") in pairs, constraint.name


def test_sources_unique_user_id_id():
    uniques = {
        (constraint.name, tuple(c.name for c in constraint.columns))
        for constraint in tables["sources"].constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("uq_sources_user_id_id", ("user_id", "id")) in uniques


def test_encrypted_tables_have_no_plaintext_columns():
    for name in ("contacts", "form_answers"):
        table = tables[name]
        for column in table.columns:
            assert not isinstance(column.type, String | Text), f"{name}.{column.name} is plaintext"
            if column.name.endswith("_enc"):
                assert isinstance(column.type, LargeBinary)
        enc_columns = [c for c in table.columns if c.name.endswith("_enc")]
        assert enc_columns


def test_contacts_and_form_answers_columns():
    assert {c.name for c in tables["contacts"].columns} >= {
        "user_id",
        "name_enc",
        "email_enc",
        "phone_enc",
        "city_enc",
        "links_enc",
    }
    assert {c.name for c in tables["form_answers"].columns} >= {
        "user_id",
        "notice_period_enc",
        "current_ctc_lpa_enc",
        "expected_ctc_lpa_enc",
        "preferred_cities_enc",
        "relocation_enc",
        "work_authorization_enc",
        "updated_at",
    }


def test_sources_store_no_raw_files():
    for column in tables["sources"].columns:
        assert not isinstance(column.type, LargeBinary), column.name


def test_ai_requests_has_no_prompt_or_personal_columns():
    forbidden = {"prompt", "response", "input", "output", "email", "name", "phone", "text"}
    names = {c.name for c in tables["ai_requests"].columns}
    assert not names & forbidden


def test_resumes_are_immutable():
    assert "updated_at" not in tables["resumes"].columns


def test_fact_defaults_and_enums():
    facts = tables["facts"]
    assert facts.c.status.server_default.arg == "unverified"
    assert facts.c.visibility.server_default.arg == "resume"
    assert isinstance(facts.c.type.type, Enum)
    assert set(facts.c.type.type.enums) == {
        "role",
        "bullet",
        "skill",
        "education",
        "project",
        "certification",
        "award",
        "language",
        "link",
    }
    assert set(facts.c.status.type.enums) == {"unverified", "verified", "rejected"}
    assert set(tables["resumes"].c.audience.type.enums) == {"startup", "gcc", "mnc", "government"}
    assert set(tables["sources"].c.kind.type.enums) == {
        "pdf",
        "docx",
        "linkedin",
        "github",
        "braindump",
        "interview",
        "form",
    }


def test_profile_versions_unique_per_user():
    uniques = {
        (constraint.name, tuple(c.name for c in constraint.columns))
        for constraint in tables["profile_versions"].constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("uq_profile_versions_user_id_version", ("user_id", "version")) in uniques


def test_useful_indexes_exist():
    index_columns = {
        (index.table.name, tuple(c.name for c in index.columns))
        for table in tables.values()
        for index in table.indexes
    }
    assert ("facts", ("user_id", "status")) in index_columns
    assert ("resumes", ("user_id",)) in index_columns
