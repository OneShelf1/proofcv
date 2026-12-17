"""Export everything held for a candidate (DPDP right of access and portability).

Two formats, as ``GET /app/export?format=`` in ``contracts/app-openapi.yaml``:

``export_raw``
    The contract's ``RawExport`` keys (account, contact, answers, sources with extracted text,
    facts in every state, resumes, suggestions, API keys as metadata, interviews), plus three
    keys the contract does not list yet (``EXTRA_RAW_KEYS``):

    - ``profile_versions``: every frozen set of verified fact ids;
    - ``ai_usage``: how many AI calls were made for the account, by purpose (counts only);
    - ``tables``: every stored row of every user-owned table, column by column, with encrypted
      columns decrypted, so nothing held is left out of the friendly view above. Two columns
      are never exported: ``users.password_hash`` and ``api_keys.key_hash``
      (``app.privacy.notice.NEVER_EXPORTED``); ``ai_requests`` rows are counted, not listed.
    - ``export_warnings``: ``"<table>.<column>: could not decrypt"`` for each stored value that
      could not be read (wrong key, corrupt row). That value is exported as
      ``{"error": "could not decrypt"}`` and the rest of the export still works.

    ``facts`` holds every fact except ``link`` facts: the contract's ``FactType`` has no
    ``link`` (links are contact details). Link facts are still in ``tables.facts``.

    :func:`contract_raw_export` drops the extra keys when a response must match the contract
    exactly.

``export_json_resume``
    A JSON Resume v1 document built only from **verified**, resume-visible facts and the contact
    record. Every entry's fact ids are listed under ``meta.proofcv.fact_ids``. Code fills every
    field from stored facts; nothing is written or reworded.

All timestamps are ISO-8601 UTC with a ``Z`` suffix. Fact dates are exported as stored.
Both exports hold contact details and private answers: serve them ``no-store`` and never log
them.
"""

from __future__ import annotations

import enum
import json
import logging
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import Table, func, select
from sqlalchemy.orm import Session

from app.db.models import (
    AIRequest,
    Fact,
    FactStatus,
    FactType,
    FactVisibility,
    InterviewSession,
    ProfileVersion,
    Resume,
    Source,
    Suggestion,
    User,
)
from app.domain import ContactInfo
from app.privacy.errors import UserNotFound
from app.privacy.notice import COUNT_ONLY_TABLES, NEVER_EXPORTED, is_encrypted, user_tables
from app.security import answers as answers_store
from app.security import apikeys, contacts
from app.security.crypto import decrypt_str

logger = logging.getLogger("proofcv.privacy")

CONTRACT_RAW_KEYS: tuple[str, ...] = (
    "exported_at",
    "profile_version",
    "account",
    "contact",
    "answers",
    "sources",
    "facts",
    "resumes",
    "suggestions",
    "api_keys",
    "interview_sessions",
)
EXTRA_RAW_KEYS: tuple[str, ...] = ("profile_versions", "ai_usage", "tables", "export_warnings")

JSON_RESUME_SCHEMA_URL = (
    "https://raw.githubusercontent.com/jsonresume/resume-schema/v1.0.0/schema.json"
)
JSON_RESUME_VERSION = "v1.0.0"
JSON_RESUME_SECTIONS: tuple[str, ...] = (
    "work",
    "education",
    "skills",
    "projects",
    "awards",
    "certificates",
    "languages",
)

# Public id prefixes required by the contract (Resume.id ^res_, Suggestion.id ^sug_).
RESUME_ID_PREFIX = "res_"
SUGGESTION_ID_PREFIX = "sug_"

# sources.kind -> the contract's Evidence.source.
_EVIDENCE_SOURCE_BY_KIND = {
    "pdf": "resume_pdf",
    "docx": "resume_docx",
    "linkedin": "linkedin_export",
    "github": "github",
    "braindump": "brain_dump",
    "interview": "interview",
    "form": "manual",
}
_EVIDENCE_SOURCES = frozenset(
    {
        "resume_pdf",
        "resume_docx",
        "linkedin_export",
        "github",
        "brain_dump",
        "interview",
        "suggestion",
        "manual",
    }
)
# Importer evidence lines: "<source>[ (<where>)]: <quote>" (app.importers.base.make_evidence).
# Parsed here rather than imported so the export does not load the importer stack.
_EVIDENCE_LINE_RE = re.compile(r"^(?P<source>[a-z_]+)(?: \((?P<where>[^)]*)\))?: (?P<quote>.*)$")
_INTERVIEW_EVIDENCE_RE = re.compile(r"stated in interview on (\d{4}-\d{2}-\d{2})", re.I)
_SUGGESTED_FACT_KEYS = (
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
)
# Encrypted columns whose plaintext is JSON (contacts.links, every form answer).
_JSON_ENCRYPTED_TABLES = frozenset({"form_answers"})
_JSON_ENCRYPTED_COLUMNS = frozenset({("contacts", "links_enc")})
_ENC_SUFFIX = "_enc"


# --------------------------------------------------------------------------- value helpers


def iso(value: datetime | date | None) -> str | None:
    """ISO-8601 in UTC with a ``Z`` suffix (a naive datetime is taken as UTC)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value.isoformat()


def jsonable(value: Any) -> Any:
    """A JSON-ready copy: UUIDs as strings, datetimes as UTC ``Z`` strings, enums as values."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, enum.Enum):
        return jsonable(value.value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return iso(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [jsonable(v) for v in value]
    if isinstance(value, bytes | bytearray | memoryview):
        raise TypeError("refusing to export raw bytes")
    return str(value)


def export_column_key(column: str) -> str:
    """Key of a column in ``tables``: encrypted ``*_enc`` columns are exported decrypted under
    the name without the suffix (``contacts.name_enc`` -> ``name``)."""
    return column[: -len(_ENC_SUFFIX)] if column.endswith(_ENC_SUFFIX) else column


def resume_public_id(resume_id: uuid.UUID) -> str:
    return RESUME_ID_PREFIX + resume_id.hex


def suggestion_public_id(suggestion_id: uuid.UUID) -> str:
    return SUGGESTION_ID_PREFIX + suggestion_id.hex


def _enum_value(value: Any) -> Any:
    return value.value if isinstance(value, enum.Enum) else value


# --------------------------------------------------------------------------- loading


def _load_user(session: Session, user_id: uuid.UUID) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise UserNotFound("no such user")
    return user


def _facts(session: Session, user_id: uuid.UUID) -> list[Fact]:
    return list(
        session.scalars(
            select(Fact).where(Fact.user_id == user_id).order_by(Fact.created_at, Fact.id)
        )
    )


def profile_version(session: Session, user_id: uuid.UUID) -> int:
    """Latest profile version, ``0`` when none was made yet."""
    value = session.scalar(
        select(func.max(ProfileVersion.version)).where(ProfileVersion.user_id == user_id)
    )
    return int(value or 0)


# --------------------------------------------------------------------------- contract views


def _host(url: str) -> str:
    """Lower-cased host of ``url`` without a leading ``www.`` (scheme optional)."""
    raw = url.strip()
    if "://" not in raw:
        raw = "//" + raw
    try:
        host = (urlsplit(raw).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def link_kind(url: str) -> str:
    """``"linkedin"``, ``"github"`` or ``"portfolio"``, decided by the host, never a substring:
    ``x.github.io`` is a portfolio, and so is any host that merely contains "github"."""
    host = _host(url)
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "linkedin"
    if host == "github.com":
        return "github"
    return "portfolio"


def contact_view(contact: ContactInfo | None) -> dict[str, Any] | None:
    """The contract's ``Contact`` shape. Every stored link is also in ``tables.contacts``."""
    if contact is None:
        return None
    linkedin = github = portfolio = None
    for link in contact.links:
        kind = link_kind(link)
        if kind == "linkedin":
            linkedin = linkedin or link
        elif kind == "github":
            github = github or link
        else:
            portfolio = portfolio or link
    return {
        "name": contact.name or "",
        "city": contact.city,
        "phone": contact.phone,
        "email": contact.email,
        "linkedin_url": linkedin,
        "github_url": github,
        "portfolio_url": portfolio,
    }


def evidence_view(fact: Fact, source_kind: str | None) -> dict[str, Any]:
    """The contract's ``Evidence`` (first evidence line). The full text is in ``tables.facts``."""
    interview = _INTERVIEW_EVIDENCE_RE.search(fact.evidence or "")
    if interview:
        return {
            "source": "interview",
            "quote": interview.group(0),
            "stated_on": interview.group(1),
        }
    lines = [line.strip() for line in (fact.evidence or "").splitlines() if line.strip()]
    match = _EVIDENCE_LINE_RE.match(lines[0]) if lines else None
    if match and match.group("source") in _EVIDENCE_SOURCES:
        source, first_quote = match.group("source"), match.group("quote")
    else:
        source = _EVIDENCE_SOURCE_BY_KIND.get(source_kind or "", "manual")
        first_quote = lines[0] if lines else ""
    quote = fact.source_quote or first_quote
    return {"source": source, "quote": quote, "stated_on": None}


def fact_view(fact: Fact, source_kind: str | None) -> dict[str, Any]:
    """The app contract's ``Fact``. Values are as stored (dates, a null confidence)."""
    return {
        "id": str(fact.id),
        "type": _enum_value(fact.type),
        "text": fact.text,
        "organization": fact.organization,
        "title": fact.title,
        "start_date": fact.start_date,
        "end_date": fact.end_date,
        "metrics": jsonable(list(fact.metrics or [])),
        "skills": list(fact.skills or []),
        "evidence": evidence_view(fact, source_kind),
        "status": _enum_value(fact.status),
        "confidence": fact.confidence,
        "visibility": _enum_value(fact.visibility),
        "source_id": None if fact.source_id is None else str(fact.source_id),
        "created_at": iso(fact.created_at),
        "verified_at": iso(fact.verified_at),
    }


def _job_ref_view(value: str | None) -> dict[str, Any]:
    """``resumes.job_ref`` is a string column: a stored JobRef JSON object, a JobPulse id, or
    empty. Nothing is invented: unknown parts (and a hash we never stored) are ``null``."""
    ref: dict[str, Any] = {
        "source": "pasted",
        "job_id": None,
        "title": None,
        "company_name": None,
        "description_sha256": None,
    }
    if not value:
        return ref
    try:
        parsed = json.loads(value)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        for key in ref:
            if key in parsed:
                ref[key] = parsed[key]
        return ref
    if value.startswith("jp_"):
        ref.update(source="jobpulse", job_id=value)
    return ref


def _bullet_view(bullet: Any) -> Any:
    if not isinstance(bullet, dict):
        return jsonable(bullet)
    return {
        "text": bullet.get("text", ""),
        "fact_ids": [str(fid) for fid in bullet.get("fact_ids", [])],
    }


def resume_view(resume: Resume) -> dict[str, Any]:
    """The contract's ``Resume``. The stored row (renderer version, key id) is in ``tables``."""
    sections = []
    for section in resume.sections or []:
        sections.append(
            {
                "name": section.get("name", section.get("heading", "")),
                "bullets": [_bullet_view(b) for b in section.get("bullets", [])],
            }
        )
    coverage = resume.keyword_coverage or {}
    return {
        "id": resume_public_id(resume.id),
        "profile_version": resume.profile_version,
        "job_ref": _job_ref_view(resume.job_ref),
        "audience": _enum_value(resume.audience),
        "template": resume.template,
        "sections": sections,
        "summary": None if resume.summary is None else _bullet_view(resume.summary),
        "honesty_report": jsonable(resume.honesty_report),
        "keyword_coverage": {
            "covered": list(coverage.get("covered", [])),
            "missing": list(coverage.get("missing", [])),
        },
        "gaps": jsonable(list(resume.gaps or [])),
        "page_count": resume.page_count,
        "created_at": iso(resume.created_at),
    }


def suggestion_view(suggestion: Suggestion) -> dict[str, Any]:
    """The contract's ``Suggestion``. ``proposed_fact`` may hold the fact itself or
    ``{"fact": {...}, "reason": ..., "key_name": ...}``; it is also exported as stored."""
    proposed = suggestion.proposed_fact or {}
    if isinstance(proposed.get("fact"), dict):
        fact = proposed["fact"]
    else:
        fact = {key: proposed[key] for key in _SUGGESTED_FACT_KEYS if key in proposed}
    return {
        "id": suggestion_public_id(suggestion.id),
        "status": _enum_value(suggestion.status),
        "fact": jsonable(fact),
        "reason": str(proposed.get("reason") or ""),
        "from_app": suggestion.from_app,
        "key_name": str(proposed.get("key_name") or ""),
        "created_at": iso(suggestion.created_at),
    }


_INTERVIEWER_ROLES = frozenset({"assistant", "interviewer", "question", "q"})
_CANDIDATE_ROLES = frozenset({"candidate", "user", "answer", "a"})


def _from_transcript(
    transcript: list[Any], target_fact_ids: list[Any] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Turns and answers from the AI layer's ``state["transcript"]`` layout
    (``[{"role": "interviewer"|"candidate", "text": ...}]``, see ``app.ai.base.interview_turn``).

    Interviewer lines become ``question`` turns; candidate lines become answers (``text``, or
    ``dont_know`` / ``skip`` when stored that way). A question's ``target_fact_id`` is the one
    stored on the line, else the session's only target fact; it is never guessed among several.
    """
    single_target = (
        str(target_fact_ids[0]) if target_fact_ids and len(target_fact_ids) == 1 else None
    )
    turns: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    for line in transcript:
        if not isinstance(line, dict):
            continue
        role = str(line.get("role", "")).strip().lower()
        text = line.get("text")
        if role in _INTERVIEWER_ROLES:
            turn: dict[str, Any] = {"turn_number": len(turns) + 1, "kind": "question"}
            if text:
                turn["question"] = str(text)
            target = line.get("target_fact_id") or single_target
            if target:
                turn["target_fact_id"] = str(target)
            turns.append(turn)
        elif role in _CANDIDATE_ROLES:
            if line.get("dont_know") is True:
                answers.append({"dont_know": True})
            elif line.get("skip") is True:
                answers.append({"skip": True})
            elif text:
                answers.append({"text": str(text)})
    return turns, answers


def interview_view(interview: InterviewSession) -> dict[str, Any]:
    """The contract's ``InterviewSessionExport``. The whole ``state`` is in ``tables``.

    Two stored layouts are read: the contract's own ``state["turns"]`` / ``state["answers"]``,
    and the AI layer's ``state["transcript"]`` (used for whichever of the two is missing).
    """
    state = interview.state or {}
    turns = state.get("turns")
    answers = state.get("answers")
    transcript = state.get("transcript")
    if isinstance(transcript, list) and transcript:
        t_turns, t_answers = _from_transcript(transcript, interview.target_fact_ids)
        if not isinstance(turns, list) or not turns:
            turns = t_turns
        if not isinstance(answers, list) or not answers:
            answers = t_answers
    return {
        "session_id": str(interview.id),
        "created_at": iso(interview.created_at),
        "turns": jsonable(turns) if isinstance(turns, list) else [],
        "answers": jsonable(answers) if isinstance(answers, list) else [],
    }


_UNREADABLE = "could not decrypt"
# What a failed read can raise: DecryptionError and JSONDecodeError are ValueErrors. A missing
# ENCRYPTION_KEY (CryptoConfigError) is not caught: then nothing can be exported at all.
_READ_ERRORS = (ValueError, TypeError)


def _warn(warnings: list[str], where: str) -> None:
    """Record an unreadable value. Only the table/column name is kept or logged."""
    message = f"{where}: {_UNREADABLE}"
    if message not in warnings:
        warnings.append(message)
    logger.warning("privacy export could not read %s", where)


def load_contact_safe(
    session: Session, user_id: uuid.UUID, warnings: list[str] | None = None
) -> ContactInfo | None:
    """``contacts.load_contact``, or ``None`` (plus a warning) when the record cannot be read.

    The exception is dropped here, not re-raised, so its message or attributes (a JSON error
    keeps the decoded text in ``.doc``) can never reach a response or a log.
    """
    try:
        return contacts.load_contact(session, user_id)
    except _READ_ERRORS:
        _warn(warnings if warnings is not None else [], "contacts")
        return None


def _answers_view(session: Session, user_id: uuid.UUID, warnings: list[str]) -> dict[str, Any]:
    try:
        stored = answers_store.load_answers(session, user_id)
    except _READ_ERRORS:
        _warn(warnings, "form_answers")
        stored = None
    if stored is None:
        # Never saved: every answer null. There is no stored time to report.
        return {**answers_store.empty_answers(), "updated_at": None}
    return jsonable(stored)


def _account_view(user: User, current_consent_version: str | None) -> dict[str, Any]:
    consent = None
    if user.consent_version is not None and user.consent_at is not None:
        consent = {"version": user.consent_version, "consent_at": iso(user.consent_at)}
    return {
        "id": str(user.id),
        "created_at": iso(user.created_at),
        "consent": consent,
        "consent_current": consent is not None
        and current_consent_version is not None
        and user.consent_version == current_consent_version,
    }


# --------------------------------------------------------------------------- stored rows


def _decrypt_column(table: str, column: str, token: Any, warnings: list[str]) -> Any:
    """The decrypted value, or ``{"error": "could not decrypt"}`` (and a warning naming only
    the table and column) when it cannot be decrypted or decoded. No exception escapes, so
    no plaintext can leak through one (``JSONDecodeError.doc`` holds the decoded text)."""
    if token is None:
        return None
    try:
        plaintext = decrypt_str(bytes(token))
        if table in _JSON_ENCRYPTED_TABLES or (table, column) in _JSON_ENCRYPTED_COLUMNS:
            return json.loads(plaintext)  # form answers are padded with spaces; json allows it
        return plaintext
    except _READ_ERRORS:
        pass  # leave the except block first: the exception (and its .doc) is dropped here
    _warn(warnings, f"{table}.{column}")
    return {"error": _UNREADABLE}


def _owner_filter(table: Table, user_id: uuid.UUID) -> Any:
    return (table.c.id if table.name == "users" else table.c.user_id) == user_id


def stored_rows(
    session: Session, user_id: uuid.UUID, warnings: list[str] | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Every row of the user row and every user-owned table (except count-only tables), every
    column except ``NEVER_EXPORTED``, encrypted columns decrypted (an unreadable one becomes
    ``{"error": "could not decrypt"}`` and is named in ``warnings``)."""
    warnings = warnings if warnings is not None else []
    out: dict[str, list[dict[str, Any]]] = {}
    for table in user_tables():
        if table.name in COUNT_ONLY_TABLES:
            continue
        columns = [c for c in table.columns if (table.name, c.name) not in NEVER_EXPORTED]
        order = [c for c in table.primary_key.columns]
        rows = session.execute(
            select(*columns).where(_owner_filter(table, user_id)).order_by(*order)
        ).all()
        exported = []
        for row in rows:
            item: dict[str, Any] = {}
            for column in columns:
                value = getattr(row, column.name)
                if is_encrypted(column):
                    value = _decrypt_column(table.name, column.name, value, warnings)
                item[export_column_key(column.name)] = jsonable(value)
            exported.append(item)
        out[table.name] = exported
    return out


def ai_usage(session: Session, user_id: uuid.UUID) -> dict[str, Any]:
    """Counts of AI calls made for the user. No prompts were ever stored."""
    rows = session.execute(
        select(AIRequest.purpose, func.count())
        .where(AIRequest.user_id == user_id)
        .group_by(AIRequest.purpose)
    ).all()
    by_purpose = {purpose: int(count) for purpose, count in sorted(rows)}
    return {"total_requests": sum(by_purpose.values()), "by_purpose": by_purpose}


# --------------------------------------------------------------------------- raw export


def export_raw(
    session: Session,
    user_id: uuid.UUID,
    *,
    current_consent_version: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Everything ProofCV holds for ``user_id`` (see the module docstring). Read-only.

    ``current_consent_version`` sets ``account.consent_current`` (``False`` when not given).
    Raises :class:`UserNotFound`.
    """
    user = _load_user(session, user_id)
    now = now or datetime.now(UTC)

    sources = list(
        session.scalars(
            select(Source).where(Source.user_id == user_id).order_by(Source.created_at, Source.id)
        )
    )
    source_kinds = {s.id: _enum_value(s.kind) for s in sources}
    # Link facts are contact details: not a contract FactType. They stay in tables.facts.
    facts = [f for f in _facts(session, user_id) if f.type != FactType.LINK]
    fact_counts = Counter(f.source_id for f in facts if f.source_id is not None)
    warnings: list[str] = []

    resumes = session.scalars(
        select(Resume).where(Resume.user_id == user_id).order_by(Resume.created_at, Resume.id)
    )
    suggestions = session.scalars(
        select(Suggestion)
        .where(Suggestion.user_id == user_id)
        .order_by(Suggestion.created_at, Suggestion.id)
    )
    interviews = session.scalars(
        select(InterviewSession)
        .where(InterviewSession.user_id == user_id)
        .order_by(InterviewSession.created_at, InterviewSession.id)
    )
    versions = session.scalars(
        select(ProfileVersion)
        .where(ProfileVersion.user_id == user_id)
        .order_by(ProfileVersion.version)
    )

    return {
        "exported_at": iso(now),
        "profile_version": profile_version(session, user_id),
        "account": _account_view(user, current_consent_version),
        "contact": contact_view(load_contact_safe(session, user_id, warnings)),
        "answers": _answers_view(session, user_id, warnings),
        "sources": [
            {
                "id": str(s.id),
                "kind": _enum_value(s.kind),
                "label": s.label,
                "fact_count": fact_counts.get(s.id, 0),
                "created_at": iso(s.created_at),
                "extracted_text": s.extracted_text,
            }
            for s in sources
        ],
        "facts": [fact_view(f, source_kinds.get(f.source_id)) for f in facts],
        "resumes": [resume_view(r) for r in resumes],
        "suggestions": [suggestion_view(s) for s in suggestions],
        "api_keys": jsonable(apikeys.list_keys(session, user_id)),
        "interview_sessions": [interview_view(i) for i in interviews],
        "profile_versions": [
            {
                "version": v.version,
                "fact_ids": [str(fid) for fid in v.fact_ids],
                "created_at": iso(v.created_at),
            }
            for v in versions
        ],
        "ai_usage": ai_usage(session, user_id),
        "tables": stored_rows(session, user_id, warnings),
        "export_warnings": warnings,  # filled while the keys above are built
    }


def contract_raw_export(raw: dict[str, Any]) -> dict[str, Any]:
    """Only the keys of the contract's ``RawExport`` (drops ``EXTRA_RAW_KEYS``)."""
    return {key: raw[key] for key in CONTRACT_RAW_KEYS}


# --------------------------------------------------------------------------- JSON Resume


def _norm(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


def _compact(entry: dict[str, Any]) -> dict[str, Any]:
    """Drop empty values (JSON Resume fields are optional)."""
    return {k: v for k, v in entry.items() if v not in (None, "", [], {})}


def _newest_first(facts: list[Fact]) -> list[Fact]:
    # Ongoing (no end date) first, then by end date, then start date; stable otherwise.
    def key(fact: Fact) -> tuple[bool, str, str]:
        ongoing = fact.end_date is None and fact.start_date is not None
        return (ongoing, fact.end_date or "", fact.start_date or "")

    return sorted(facts, key=key, reverse=True)


def _date_le(a: str, b: str) -> bool:
    """``a <= b`` for stored dates of any precision (YYYY, YYYY-MM, YYYY-MM-DD), compared at
    the coarser of the two (``"2021"`` is within ``"2021-06"`` .. ``"2021-12"``)."""
    n = min(len(a), len(b))
    return a[:n] <= b[:n]


def _within(date_value: str | None, role: Fact) -> bool:
    if not date_value or not role.start_date:
        return False
    return _date_le(role.start_date, date_value) and (
        role.end_date is None or _date_le(date_value, role.end_date)
    )


def _only(candidates: list[Fact]) -> Fact | None:
    return candidates[0] if len(candidates) == 1 else None


def _role_for_bullet(bullet: Fact, roles: list[Fact]) -> Fact | None:
    """The one role a bullet belongs to, or ``None`` when the evidence does not decide it.

    Placing a bullet under the wrong title presents the work as done in that role (an
    internship bullet under a later senior title is claim inflation), so this never guesses:

    1. Only roles at the bullet's organization are candidates.
    2. If the bullet names a title, only roles with that title remain (none: unplaced).
    3. If the bullet has a date, only roles whose date range holds it remain (none: unplaced;
       a sole role with no dates at all is kept, since nothing contradicts it).
    4. The bullet is placed only if exactly one role is left; ties are never broken by
       seniority or recency.
    """
    org = _norm(bullet.organization)
    if not org:
        return None
    candidates = [role for role in roles if _norm(role.organization) == org]
    if bullet.title:
        candidates = [role for role in candidates if _norm(role.title) == _norm(bullet.title)]
    bullet_date = bullet.start_date or bullet.end_date
    if bullet_date and not (len(candidates) == 1 and not candidates[0].start_date):
        # A sole role with no dates cannot contradict the bullet's date; otherwise the
        # bullet's date must fall inside the role's range.
        candidates = [role for role in candidates if _within(bullet_date, role)]
    return _only(candidates)


_DEGREE_AREA_RE = re.compile(r"^(?P<degree>[^()]+?)\s*\((?P<area>[^()]+)\)\s*$")
_GRADE_UNIT_RE = re.compile(r"gpa|%|percent|marks", re.I)


def _number(value: Any) -> str:
    """The stored number with every digit kept: never rounded, never in exponent notation.

    ``8.123456789`` stays ``8.123456789``, ``1234567`` stays ``1234567`` and an integral float
    (``84.0``) loses only its ``.0``. Non-numbers are returned as stored.
    """
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return str(value)
    if isinstance(value, int):
        return str(value)
    exact = Decimal(repr(value)) if isinstance(value, float) else value  # repr: shortest exact
    if not exact.is_finite():
        return str(value)
    text = format(exact, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _score(metrics: list[dict[str, Any]]) -> str | None:
    """The grade as stored in the fact's metrics, else None.

    Percentages read ``84%``; every other grade reads unit first, as in the contract's example
    (``CGPA 8.1``). The value keeps every stored digit (see :func:`_number`).
    """
    for metric in metrics or []:
        unit = str(metric.get("unit", "")).strip()
        if not _GRADE_UNIT_RE.search(unit):
            continue
        value = _number(metric.get("value"))
        if unit == "%" or unit.lower() in ("percent", "percentage"):
            return f"{value}%"
        return f"{unit} {value}"
    return None


def _education_entry(fact: Fact) -> dict[str, Any]:
    study_type, area = fact.title, None
    if fact.title:
        match = _DEGREE_AREA_RE.match(fact.title)
        if match:
            study_type, area = match.group("degree").strip(), match.group("area").strip()
    return _compact(
        {
            "institution": fact.organization,
            "studyType": study_type,
            "area": area,
            "startDate": fact.start_date,
            "endDate": fact.end_date,
            "score": _score(fact.metrics),
        }
    )


def _basics(contact: ContactInfo | None, latest_role: Fact | None) -> dict[str, Any]:
    label = None
    if latest_role is not None:
        label = ", ".join(p for p in (latest_role.title, latest_role.organization) if p) or None
    basics: dict[str, Any] = {"label": label}
    if contact is not None:
        profiles = []
        url = None
        for link in contact.links:
            kind = link_kind(link)
            if kind == "linkedin":
                profiles.append({"network": "LinkedIn", "url": link})
            elif kind == "github":
                profiles.append({"network": "GitHub", "url": link})
            elif url is None:
                url = link
            else:
                profiles.append({"network": "Website", "url": link})
        basics.update(
            name=contact.name,
            email=contact.email,
            phone=contact.phone,
            url=url,
            location={"city": contact.city} if contact.city else None,
            profiles=profiles,
        )
    return _compact(basics)


def export_json_resume(
    session: Session, user_id: uuid.UUID, *, now: datetime | None = None
) -> dict[str, Any]:
    """A JSON Resume v1 document for ``user_id`` (see :func:`build_json_resume`).

    Raises :class:`UserNotFound`.
    """
    _load_user(session, user_id)
    warnings: list[str] = []
    doc = build_json_resume(
        _facts(session, user_id),
        load_contact_safe(session, user_id, warnings),
        profile_version=profile_version(session, user_id),
        now=now,
    )
    if warnings:
        doc["meta"]["proofcv"]["warnings"] = warnings
    return doc


def build_json_resume(
    facts: Iterable[Fact],
    contact: ContactInfo | None,
    *,
    profile_version: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """A JSON Resume v1 document from verified, resume-visible facts and the contact record.

    Unverified, rejected and private facts never appear; ``link`` facts are contact data and
    appear only through the contact record. Private form answers are never included. Every
    value is copied from a stored fact or the contact record; nothing is written or reworded.
    ``meta.proofcv.fact_ids[section][i]`` lists the fact ids behind ``section[i]``.

    A bullet is a work highlight only when exactly one verified role can hold it (see
    :func:`_role_for_bullet`). Every other verified bullet (no organization, no verified role
    there, or several roles it could belong to) is kept, text and all, in
    ``meta.proofcv.unplaced`` and its id in ``meta.proofcv.unplaced_fact_ids``: never dropped,
    never put under a guessed title.

    A skill is named by its skill name only when the fact says nothing else; otherwise the
    fact's own text is the name, so a hedge ("Familiar with Kubernetes") is never stripped.
    """
    now = now or datetime.now(UTC)
    usable = [
        f
        for f in facts
        if f.status == FactStatus.VERIFIED
        and f.visibility == FactVisibility.RESUME
        and f.type != FactType.LINK
    ]
    by_type: dict[FactType, list[Fact]] = {t: [] for t in FactType}
    for fact in usable:
        by_type[FactType(fact.type)].append(fact)

    fact_ids: dict[str, list[list[str]]] = {name: [] for name in JSON_RESUME_SECTIONS}
    doc: dict[str, Any] = {"$schema": JSON_RESUME_SCHEMA_URL}

    # work: roles newest first, each with the bullets of that role.
    roles = _newest_first(by_type[FactType.ROLE])
    highlights: dict[uuid.UUID, list[Fact]] = {role.id: [] for role in roles}
    unplaced: list[dict[str, Any]] = []
    for bullet in by_type[FactType.BULLET]:
        role = _role_for_bullet(bullet, roles)
        if role is None:
            unplaced.append(
                _compact(
                    {
                        "fact_id": str(bullet.id),
                        "text": bullet.text,
                        "organization": bullet.organization,
                        "title": bullet.title,
                        "startDate": bullet.start_date,
                        "endDate": bullet.end_date,
                    }
                )
            )
        else:
            highlights[role.id].append(bullet)
    work = []
    for role in roles:
        bullets = highlights[role.id]
        work.append(
            _compact(
                {
                    "name": role.organization,
                    "position": role.title,
                    "startDate": role.start_date,
                    "endDate": role.end_date,
                    "highlights": [b.text for b in bullets],
                }
            )
        )
        fact_ids["work"].append([str(role.id), *(str(b.id) for b in bullets)])

    education = []
    for fact in _newest_first(by_type[FactType.EDUCATION]):
        education.append(_education_entry(fact))
        fact_ids["education"].append([str(fact.id)])

    # skills: one entry per distinct name, citing every fact that names it. The bare skill name
    # is used only when the fact's text is exactly that name; any qualifier keeps the text.
    skills: list[dict[str, Any]] = []
    skill_index: dict[str, int] = {}
    for fact in by_type[FactType.SKILL]:
        names = list(fact.skills or [])
        text = fact.text.strip()
        name = names[0] if len(names) == 1 and _norm(names[0]) == _norm(text) else text
        key = _norm(name)
        if key in skill_index:
            fact_ids["skills"][skill_index[key]].append(str(fact.id))
            continue
        skill_index[key] = len(skills)
        skills.append(_compact({"name": name, "keywords": names if len(names) > 1 else []}))
        fact_ids["skills"].append([str(fact.id)])

    projects = []
    for fact in _newest_first(by_type[FactType.PROJECT]):
        projects.append(
            _compact(
                {
                    "name": fact.title or fact.text,
                    "description": fact.text if fact.title else None,
                    "entity": fact.organization,
                    "startDate": fact.start_date,
                    "endDate": fact.end_date,
                    "keywords": list(fact.skills or []),
                }
            )
        )
        fact_ids["projects"].append([str(fact.id)])

    awards = []
    for fact in _newest_first(by_type[FactType.AWARD]):
        awards.append(
            _compact(
                {
                    "title": fact.title or fact.text,
                    "awarder": fact.organization,
                    "date": fact.start_date or fact.end_date,
                    "summary": fact.text if fact.title else None,
                }
            )
        )
        fact_ids["awards"].append([str(fact.id)])

    certificates = []
    for fact in _newest_first(by_type[FactType.CERTIFICATION]):
        certificates.append(
            _compact(
                {
                    "name": fact.title or fact.text,
                    "issuer": fact.organization,
                    "date": fact.start_date or fact.end_date,
                }
            )
        )
        fact_ids["certificates"].append([str(fact.id)])

    languages = []
    for fact in by_type[FactType.LANGUAGE]:
        languages.append({"language": (fact.title or fact.text).strip()})
        fact_ids["languages"].append([str(fact.id)])

    latest_role = roles[0] if roles else None
    doc["basics"] = _basics(contact, latest_role)
    doc.update(
        work=work,
        education=education,
        skills=skills,
        projects=projects,
        awards=awards,
        certificates=certificates,
        languages=languages,
    )
    exported_at = iso(now)
    doc["meta"] = {
        "version": JSON_RESUME_VERSION,
        "lastModified": exported_at,
        "proofcv": {
            "exported_at": exported_at,
            "profile_version": profile_version,
            "basics_fact_ids": [str(latest_role.id)] if latest_role is not None else [],
            "fact_ids": fact_ids,
            "unplaced_fact_ids": [entry["fact_id"] for entry in unplaced],
            "unplaced": unplaced,
        },
    }
    return doc
