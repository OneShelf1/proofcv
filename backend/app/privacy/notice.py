"""Machine-readable privacy notice: every column ProofCV stores about a candidate.

``PRIVACY_FIELDS`` is generated from the SQLAlchemy models, so a new column shows up here
automatically. What code cannot know (why a column is kept) comes from ``_WHY``; a column with
no entry gets ``why=None`` and the test suite fails until someone writes the reason down.
``encrypted`` is read from the column type (every ``LargeBinary`` column holds a Fernet token),
``sent_to_ai`` from the fact fields the AI layer actually sends (``app.ai.base``), plus the text
columns that feed AI calls (imported text, the interview state, and the AI-written resume lines
and summary, which the AI judge reads). The test suite checks this flag against the payloads a
mocked provider really sends. The privacy page and the export are checked against this list.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from sqlalchemy import Column, LargeBinary, Table

from app.ai.base import _FACT_FIELDS_FOR_AI
from app.db.base import Base
from app.db.models import USER_OWNED_TABLES

# The user row itself plus every table that holds a user_id.
USER_TABLES: tuple[str, ...] = ("users", *USER_OWNED_TABLES)

ExportMode = Literal["full", "count_only", "never"]

# One-way hashes: stored instead of a secret, never exported (a hash of a password or key is
# useless to the candidate and helps an attacker), except the email hash, which is only a
# lookup key and is exported so the candidate sees exactly what is held.
HASHED: frozenset[tuple[str, str]] = frozenset(
    {("users", "email_hash"), ("users", "password_hash"), ("api_keys", "key_hash")}
)
NEVER_EXPORTED: frozenset[tuple[str, str]] = frozenset(
    {("users", "password_hash"), ("api_keys", "key_hash")}
)
# ai_requests holds usage only; the export gives counts, not rows.
COUNT_ONLY_TABLES: frozenset[str] = frozenset({"ai_requests"})

# Columns whose content can be sent to an AI provider, always after contact redaction
# (app.ai.redact) and only when AI_PROVIDER is claude or ollama.
_AI_TEXT_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        ("sources", "extracted_text"),  # fact extraction on import
        ("interview_sessions", "state"),  # interview transcript and context
        # Resume lines and the summary are written by the AI (tailor) and then sent to the
        # AI judge (app.honesty.check_draft -> provider.judge) before they are stored.
        ("resumes", "sections"),
        ("resumes", "summary"),
    }
)
SENT_TO_AI: frozenset[tuple[str, str]] = _AI_TEXT_COLUMNS | frozenset(
    ("facts", name) for name in _FACT_FIELDS_FOR_AI
)

_WHY: dict[tuple[str, str], str] = {
    # users
    ("users", "id"): "Internal account id.",
    ("users", "email_hash"): "Keyed hash of the login email, to find the account at login.",
    ("users", "password_hash"): "argon2id hash of the password, to check logins.",
    ("users", "email_enc"): "Login email, encrypted, so the account email is never lost.",
    ("users", "session_version"): "Bumped on password change or log-out-everywhere.",
    ("users", "created_at"): "When the account was created.",
    ("users", "consent_at"): "When the candidate accepted the privacy notice.",
    ("users", "consent_version"): "Which version of the notice was accepted.",
    # contacts
    ("contacts", "user_id"): "Owner of the record.",
    ("contacts", "name_enc"): "Name for the resume header, encrypted.",
    ("contacts", "email_enc"): "Email for the resume header, encrypted.",
    ("contacts", "phone_enc"): "Phone for the resume header, encrypted.",
    ("contacts", "city_enc"): "City (never a full address) for the resume header, encrypted.",
    ("contacts", "links_enc"): "LinkedIn, GitHub and portfolio links, encrypted.",
    ("contacts", "contact_version"): "Changes when the contact record changes (cache keys).",
    ("contacts", "updated_at"): "When the contact record last changed.",
    # sources
    ("sources", "id"): "Internal id of an import.",
    ("sources", "user_id"): "Owner of the import.",
    ("sources", "kind"): "What was imported (resume PDF, LinkedIn export, GitHub...).",
    ("sources", "label"): "File name or short description, shown in the import list.",
    ("sources", "extracted_text"): "Text read from the import, contact details removed; "
    "the uploaded file itself is never kept.",
    ("sources", "created_at"): "When the import happened.",
    # facts
    ("facts", "id"): "Fact id that every resume line cites.",
    ("facts", "user_id"): "Owner of the fact.",
    ("facts", "type"): "Kind of fact (role, bullet, skill, education...).",
    ("facts", "text"): "The fact in the candidate's words.",
    ("facts", "organization"): "Employer, college or issuer.",
    ("facts", "title"): "Job title, degree or certificate name.",
    ("facts", "start_date"): "Start date.",
    ("facts", "end_date"): "End date (empty means present).",
    ("facts", "metrics"): "Numbers exactly as the evidence states them.",
    ("facts", "skills"): "Skills and tools the fact shows.",
    ("facts", "source_id"): "Import the fact came from.",
    ("facts", "source_quote"): "Exact text the fact was read from.",
    ("facts", "evidence"): "Where the fact came from, for the candidate to check.",
    ("facts", "status"): "unverified, verified or rejected; only verified facts reach a resume.",
    ("facts", "confidence"): "How sure the extractor was.",
    ("facts", "visibility"): "resume or private (private facts never reach a resume).",
    ("facts", "created_at"): "When the fact was added.",
    ("facts", "verified_at"): "When the candidate verified the fact.",
    # profile_versions
    ("profile_versions", "id"): "Internal id.",
    ("profile_versions", "user_id"): "Owner of the profile version.",
    ("profile_versions", "version"): "Profile version number resumes are built from.",
    ("profile_versions", "fact_ids"): "The verified facts frozen in this version.",
    ("profile_versions", "created_at"): "When the version was made.",
    # resumes
    ("resumes", "id"): "Resume id.",
    ("resumes", "user_id"): "Owner of the resume.",
    ("resumes", "profile_version"): "Profile version the resume was built from.",
    ("resumes", "job_ref"): "The job the resume was tailored for.",
    ("resumes", "audience"): "Employer type (startup, GCC, MNC, government).",
    ("resumes", "template"): "Template used to render the PDF.",
    ("resumes", "sections"): "Resume lines, each citing verified facts.",
    ("resumes", "summary"): "Summary line citing verified facts, if any.",
    ("resumes", "honesty_report"): "Result of the honesty checks.",
    ("resumes", "keyword_coverage"): "Job keywords covered and missing, computed by code.",
    ("resumes", "gaps"): "Job requirements the profile lacks (never on the resume).",
    ("resumes", "page_count"): "Pages in the rendered PDF.",
    ("resumes", "pdf_template_version"): "Renderer version, so the PDF can be re-rendered.",
    ("resumes", "api_key_id"): "API key that created the resume, if any.",
    ("resumes", "created_at"): "When the resume was made.",
    # form_answers
    ("form_answers", "user_id"): "Owner of the answers.",
    ("form_answers", "notice_period_enc"): "Notice period for application forms, encrypted.",
    ("form_answers", "current_ctc_lpa_enc"): "Current CTC for application forms, encrypted.",
    ("form_answers", "expected_ctc_lpa_enc"): "Expected CTC for application forms, encrypted.",
    ("form_answers", "preferred_cities_enc"): "Preferred cities for forms, encrypted.",
    ("form_answers", "relocation_enc"): "Willingness to relocate, encrypted.",
    ("form_answers", "work_authorization_enc"): "Work authorization for forms, encrypted.",
    ("form_answers", "updated_at"): "When the answers last changed.",
    # api_keys
    ("api_keys", "id"): "API key id.",
    ("api_keys", "user_id"): "Owner of the key.",
    ("api_keys", "name"): "Name the candidate gave the key.",
    ("api_keys", "key_hash"): "SHA-256 of the key, to check requests; the key is never stored.",
    ("api_keys", "prefix"): "First characters of the key, to tell keys apart.",
    ("api_keys", "scopes"): "What the key may do.",
    ("api_keys", "created_at"): "When the key was created.",
    ("api_keys", "last_used_at"): "When the key was last used.",
    ("api_keys", "revoked_at"): "When the key was revoked.",
    # suggestions
    ("suggestions", "id"): "Suggestion id.",
    ("suggestions", "user_id"): "Owner of the suggestion.",
    ("suggestions", "from_app"): "App that sent the suggestion (self-declared).",
    ("suggestions", "proposed_fact"): "The proposed fact, pending until the candidate decides.",
    ("suggestions", "status"): "pending, accepted or rejected.",
    ("suggestions", "created_at"): "When the suggestion arrived.",
    ("suggestions", "decided_at"): "When the candidate decided.",
    # ai_requests
    ("ai_requests", "id"): "Usage row id.",
    ("ai_requests", "user_id"): "Account the AI call was for.",
    ("ai_requests", "purpose"): "Which feature made the call (import, judge...).",
    ("ai_requests", "provider"): "AI provider used.",
    ("ai_requests", "model"): "Model used.",
    ("ai_requests", "tokens_in"): "Input token count, for cost control.",
    ("ai_requests", "tokens_out"): "Output token count, for cost control.",
    ("ai_requests", "cost_usd"): "Estimated cost.",
    ("ai_requests", "created_at"): "When the call was made.",
    # interview_sessions
    ("interview_sessions", "id"): "Interview id.",
    ("interview_sessions", "user_id"): "Owner of the interview.",
    ("interview_sessions", "target_fact_ids"): "Facts the interview is about.",
    ("interview_sessions", "state"): "Questions, answers and proposals (no contact details).",
    ("interview_sessions", "status"): "active, done or abandoned.",
    ("interview_sessions", "created_at"): "When the interview started.",
    ("interview_sessions", "updated_at"): "When the interview last changed.",
    # resume_quota
    ("resume_quota", "api_key_id"): "API key the daily resume quota is counted for.",
    ("resume_quota", "day"): "UTC day of the count.",
    ("resume_quota", "user_id"): "Owner of the key.",
    ("resume_quota", "attempts"): "Resume requests made with the key that day.",
}


@dataclass(frozen=True)
class PrivacyField:
    table: str
    column: str
    sql_type: str
    why: str | None
    encrypted: bool
    hashed: bool
    sent_to_ai: bool
    export: ExportMode

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def user_tables() -> list[Table]:
    """The ``Table`` objects of the user row and every user-owned table, in USER_TABLES order."""
    return [Base.metadata.tables[name] for name in USER_TABLES]


def is_encrypted(column: Column[Any]) -> bool:
    return isinstance(column.type, LargeBinary)


def _export_mode(table: str, column: str) -> ExportMode:
    if (table, column) in NEVER_EXPORTED:
        return "never"
    if table in COUNT_ONLY_TABLES:
        return "count_only"
    return "full"


def build_privacy_fields() -> tuple[PrivacyField, ...]:
    fields = []
    for table in user_tables():
        for column in table.columns:
            key = (table.name, column.name)
            fields.append(
                PrivacyField(
                    table=table.name,
                    column=column.name,
                    sql_type=type(column.type).__name__,
                    why=_WHY.get(key),
                    encrypted=is_encrypted(column),
                    hashed=key in HASHED,
                    sent_to_ai=key in SENT_TO_AI,
                    export=_export_mode(*key),
                )
            )
    return tuple(fields)


PRIVACY_FIELDS: tuple[PrivacyField, ...] = build_privacy_fields()


def privacy_fields_json() -> list[dict[str, Any]]:
    """``PRIVACY_FIELDS`` as plain dicts (for the privacy page)."""
    return [field.as_dict() for field in PRIVACY_FIELDS]
