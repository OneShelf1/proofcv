"""Tailoring with the database: resolve the job, load the verified profile, tailor, store.

Resumes are immutable: this module only inserts ``resumes`` rows and reads them. There is no
update path; a new request (or a changed profile) creates a new resume with a new id. PDFs are
never stored; :func:`resume_pdf` renders one on request.

Every write only flushes; the caller commits (the API route, after the response is built).
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import (
    Audience,
    Fact,
    FactStatus,
    FactVisibility,
    Resume,
    Source,
)
from app.domain import ContactInfo
from app.ids import from_resume_id, to_resume_id
from app.render import RENDERER_VERSION, render_resume_pdf
from app.security.contacts import contact_version, load_contact
from app.tailor.builder import TailorResult, employment_months, tailor_core
from app.tailor.errors import InvalidTailorRequest, ResumeNotFound
from app.tailor.jobs import JobPulseClient
from app.tailor.profile import current_profile_version, snapshot_fact_ids
from app.tailor.requirements import normalise_job_text

logger = logging.getLogger("proofcv.tailor.service")

AUDIENCES = frozenset(a.value for a in Audience)
JOB_DESCRIPTION_MIN = 50
JOB_DESCRIPTION_MAX = 20000
JOB_REF_MAX = 500  # resumes.job_ref is String(500)
# resumes.pdf_template_version is String(32); RENDERER_VERSION is longer, so a short hash.
PDF_TEMPLATE_VERSION = "r-" + hashlib.sha256(RENDERER_VERSION.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- helpers


def _uuid(value: uuid.UUID | str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _value(value: Any) -> Any:
    return getattr(value, "value", value)


def fact_dict(fact: Fact) -> dict[str, Any]:
    """A fact row as the dict the honesty, AI and render layers take (no evidence)."""
    return {
        "id": str(fact.id),
        "type": _value(fact.type),
        "text": fact.text,
        "organization": fact.organization,
        "title": fact.title,
        "start_date": fact.start_date,
        "end_date": fact.end_date,
        "metrics": [dict(m) for m in (fact.metrics or []) if isinstance(m, dict)],
        "skills": list(fact.skills or []),
        "status": _value(fact.status),
        "visibility": _value(fact.visibility),
    }


def _load_facts(
    session: Session, user_id: uuid.UUID, ids: list[uuid.UUID] | None = None
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Verified, resume-visible facts (optionally limited to ``ids``) and their source kinds."""
    query = (
        select(Fact, Source.kind)
        .outerjoin(Source, (Source.id == Fact.source_id) & (Source.user_id == Fact.user_id))
        .where(
            Fact.user_id == user_id,
            Fact.status == FactStatus.VERIFIED,
            Fact.visibility == FactVisibility.RESUME,
        )
        .order_by(Fact.created_at, Fact.id)
    )
    if ids is not None:
        if not ids:
            return [], {}
        query = query.where(Fact.id.in_(ids))
    facts: list[dict[str, Any]] = []
    kinds: dict[str, str] = {}
    for fact, kind in session.execute(query):
        facts.append(fact_dict(fact))
        if kind is not None:
            kinds[str(fact.id)] = _value(kind)
    return facts, kinds


def _bind(provider: Any, contact: ContactInfo | None, session: Session, user_id: uuid.UUID) -> Any:
    """Bind the candidate's contact (redacted before every AI call), session and user id."""
    bind = getattr(provider, "bind", None)
    if callable(bind):
        return bind(contact=contact, session=session, user_id=user_id)
    return provider


def _job_ref(job: dict[str, Any], max_pages: int | None = None) -> dict[str, Any]:
    """The stored job reference. ``max_pages`` (the page ceiling the resume was made for) is
    kept here too, so a later re-render uses the same ceiling; it is not part of the contract
    ``job_ref`` and :func:`_load_job_ref` never returns it."""
    digest = hashlib.sha256(normalise_job_text(job.get("text") or "").encode("utf-8")).hexdigest()
    ref: dict[str, Any] = {
        "source": job["source"],
        "job_id": job.get("job_id"),
        "title": job.get("title"),
        "company_name": job.get("company_name"),
        "description_sha256": digest,
    }
    if max_pages is not None:
        ref["max_pages"] = max_pages
    return ref


def _stored_max_pages(value: str | None) -> int | None:
    """The page ceiling stored with a resume (None for rows made before it was stored)."""
    try:
        parsed = json.loads(value or "")
    except ValueError:
        return None
    pages = parsed.get("max_pages") if isinstance(parsed, dict) else None
    return pages if pages in (1, 2) else None


def _dump_job_ref(ref: dict[str, Any]) -> str:
    """Compact JSON for ``resumes.job_ref`` (String(500)); long titles are shortened to fit."""
    ref = dict(ref)
    text = json.dumps(ref, separators=(",", ":"), ensure_ascii=False)
    for name in ("company_name", "title"):
        while len(text) > JOB_REF_MAX and ref.get(name):
            ref[name] = ref[name][: max(0, len(ref[name]) - (len(text) - JOB_REF_MAX) - 1)] or None
            text = json.dumps(ref, separators=(",", ":"), ensure_ascii=False)
    return text


def _load_job_ref(value: str | None) -> dict[str, Any]:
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
        ref.update({k: parsed[k] for k in ref if k in parsed})
    elif value.startswith("jp_"):
        ref.update(source="jobpulse", job_id=value)
    elif value.startswith("sha256:"):
        ref["description_sha256"] = value[len("sha256:") :]
    return ref


def resume_dict(row: Resume) -> dict[str, Any]:
    """The contract ``Resume`` for a stored row (keyword_coverage without the stored score)."""
    coverage = row.keyword_coverage or {}
    return {
        "id": to_resume_id(row.id),
        "profile_version": row.profile_version,
        "job_ref": _load_job_ref(row.job_ref),
        "audience": _value(row.audience),
        "template": row.template,
        "sections": [
            {
                "name": s.get("name", s.get("heading", "")),
                "bullets": [
                    {"text": b.get("text", ""), "fact_ids": [str(i) for i in b.get("fact_ids", [])]}
                    for b in s.get("bullets", [])
                ],
            }
            for s in row.sections or []
        ],
        "summary": (
            None
            if row.summary is None
            else {
                "text": row.summary.get("text", ""),
                "fact_ids": [str(i) for i in row.summary.get("fact_ids", [])],
            }
        ),
        "honesty_report": row.honesty_report,
        "keyword_coverage": {
            "covered": list(coverage.get("covered", [])),
            "missing": list(coverage.get("missing", [])),
        },
        "gaps": list(row.gaps or []),
        "page_count": row.page_count,
        "created_at": _iso(row.created_at),
    }


def resume_list_item(row: Resume) -> dict[str, Any]:
    """The app contract's ``ResumeListItem``."""
    full = resume_dict(row)
    keys = ("id", "profile_version", "job_ref", "audience", "template", "page_count", "created_at")
    return {k: full[k] for k in keys}


# --------------------------------------------------------------------------- tailoring


def resolve_job(
    *,
    job_id: str | None,
    job_description: str | None,
    settings: Settings | None = None,
    jobs_client: JobPulseClient | None = None,
) -> dict[str, Any]:
    """The job to tailor for, read and checked before any AI call.

    Raises InvalidTailorRequest, JobNotFound, JobClosed, JobExpired, JobPulseUnavailable.
    """
    if (job_id is None) == (job_description is None):
        raise InvalidTailorRequest("Give exactly one of job_id or job_description.")
    if job_id is not None:
        client = jobs_client or JobPulseClient(settings)
        data = client.get_job(job_id)  # refuses closed and expired jobs
        return {
            "source": "jobpulse",
            "job_id": data["id"],
            "title": data.get("title"),
            "company_name": (data.get("company") or {}).get("name"),
            "company_type": (data.get("company") or {}).get("type"),
            "text": data.get("description") or "",
            "must_have_skills": list(data.get("must_have_skills") or []),
            "nice_to_have_skills": list(data.get("nice_to_have_skills") or []),
        }
    if not isinstance(job_description, str):
        raise InvalidTailorRequest("job_description must be a string.")
    text = normalise_job_text(job_description)
    if not JOB_DESCRIPTION_MIN <= len(text) <= JOB_DESCRIPTION_MAX:
        raise InvalidTailorRequest(
            f"job_description must be {JOB_DESCRIPTION_MIN} to {JOB_DESCRIPTION_MAX} characters."
        )
    return {
        "source": "pasted",
        "job_id": None,
        "title": None,
        "company_name": None,
        "company_type": None,
        "text": text,
        "must_have_skills": [],
        "nice_to_have_skills": [],
    }


def tailor_resume_detailed(
    session: Session,
    user_id: uuid.UUID | str,
    *,
    job_id: str | None = None,
    job_description: str | None = None,
    audience: str,
    max_pages: int | None = 2,
    provider: Any,
    api_key_id: uuid.UUID | str | None = None,
    settings: Settings | None = None,
    jobs_client: JobPulseClient | None = None,
    today: date | None = None,
    resolved_job: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], TailorResult]:
    """:func:`tailor_resume`, also returning the run (mode, notes, PDF bytes)."""
    user_id = _uuid(user_id)
    if audience not in AUDIENCES:
        raise InvalidTailorRequest("audience must be startup, gcc, mnc or government.")
    if max_pages is None:
        max_pages = 2
    if max_pages not in (1, 2):
        raise InvalidTailorRequest("max_pages must be 1 or 2.")
    settings = settings or get_settings()

    if resolved_job is not None:  # already read and checked by the caller (see resolve_job)
        job = resolved_job
    else:
        job = resolve_job(
            job_id=job_id,
            job_description=job_description,
            settings=settings,
            jobs_client=jobs_client,
        )

    version = current_profile_version(session, user_id)
    facts, kinds = _load_facts(session, user_id, snapshot_fact_ids(session, user_id, version))
    contact = load_contact(session, user_id)
    bound = _bind(provider, contact, session, user_id)

    result = tailor_core(
        facts,
        job,
        audience=audience,
        max_pages=max_pages,
        provider=bound,
        contact=contact,
        source_kinds=kinds,
        today=today,
    )

    row = Resume(
        id=uuid.uuid4(),
        user_id=user_id,
        profile_version=version,
        job_ref=_dump_job_ref(_job_ref(job, max_pages)),
        audience=Audience(audience),
        template=result.template,
        sections=result.sections,
        summary=result.summary,
        honesty_report=result.honesty_report,
        keyword_coverage=result.keyword_coverage,
        gaps=result.gaps,
        page_count=result.page_count,
        pdf_template_version=PDF_TEMPLATE_VERSION,
        api_key_id=_uuid(api_key_id) if api_key_id is not None else None,
        created_at=datetime.now(UTC).replace(microsecond=0),
    )
    session.add(row)
    session.flush()
    logger.info("stored a resume (mode=%s, pages=%d)", result.mode, result.page_count)
    return resume_dict(row), result


def tailor_resume(
    session: Session,
    user_id: uuid.UUID | str,
    *,
    job_id: str | None = None,
    job_description: str | None = None,
    audience: str,
    max_pages: int | None = 2,
    provider: Any,
    api_key_id: uuid.UUID | str | None = None,
    settings: Settings | None = None,
    jobs_client: JobPulseClient | None = None,
    today: date | None = None,
    resolved_job: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tailor, check, render and store a new immutable resume; returns the contract Resume.

    Give exactly one of ``job_id`` (JobPulse; closed/expired jobs refused) or
    ``job_description``. ``provider`` is an AI provider (``app.ai.get_provider()``); with
    AI_PROVIDER=none the bullets are the original verified fact text and summary is null.

    Raises InvalidTailorRequest (ValueError), JobNotFound, JobClosed, JobExpired,
    JobPulseUnavailable (all before any AI call), HonestyFailed(report) (nothing stored),
    PageLimitExceeded, RenderCheckFailed, app.render.RendererUnavailable, and lets
    app.domain.AIOutputInvalid from the honesty judge propagate. Flushes; the caller commits.

    ``resolved_job`` (from :func:`resolve_job`) lets the API read and check the job first,
    reserve the daily quota, then tailor without asking JobPulse twice.
    """
    resume, _ = tailor_resume_detailed(
        session,
        user_id,
        job_id=job_id,
        job_description=job_description,
        audience=audience,
        max_pages=max_pages,
        provider=provider,
        api_key_id=api_key_id,
        settings=settings,
        jobs_client=jobs_client,
        today=today,
        resolved_job=resolved_job,
    )
    return resume


# --------------------------------------------------------------------------- reading


def _row(session: Session, user_id: uuid.UUID | str, resume_id: str) -> Resume | None:
    try:
        rid = from_resume_id(resume_id)
    except ValueError:
        return None
    return session.scalars(
        select(Resume).where(Resume.id == rid, Resume.user_id == _uuid(user_id))
    ).first()


def get_resume(session: Session, user_id: uuid.UUID | str, resume_id: str) -> dict[str, Any] | None:
    """The contract Resume, or None for an unknown, malformed or someone else's id."""
    row = _row(session, user_id, resume_id)
    return None if row is None else resume_dict(row)


def list_resumes(session: Session, user_id: uuid.UUID | str) -> list[dict[str, Any]]:
    """The candidate's resumes, newest first, as app-contract ``ResumeListItem`` dicts."""
    rows = session.scalars(
        select(Resume)
        .where(Resume.user_id == _uuid(user_id))
        .order_by(Resume.created_at.desc(), Resume.id)
    )
    return [resume_list_item(row) for row in rows]


def resume_etag(resume: dict[str, Any]) -> str:
    """Strong ETag of the resume JSON. Resumes are immutable, so it never changes for an id."""
    return f'"{resume["id"]}-v1"'


def pdf_etag(resume_id: str, contact_ver: int | None, template: str, facts_digest: str = "") -> str:
    """Strong ETag of a rendered PDF: a hash of the resume id, the contact record's version,
    the template/renderer version and ``facts_digest`` (see :func:`cited_facts_digest`), so an
    edit to a cited fact changes the tag. Distinct from the JSON tag."""
    material = f"{resume_id}|c{contact_ver or 0}|{template}|{RENDERER_VERSION}|f{facts_digest}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:20]
    return f'"{resume_id}-pdf-{digest}"'


def _cited_ids(resume: dict[str, Any]) -> list[str]:
    lines = ([resume["summary"]] if resume["summary"] else []) + [
        b for s in resume["sections"] for b in s["bullets"]
    ]
    out: list[str] = []
    for line in lines:
        for fid in line["fact_ids"]:
            if fid not in out:
                out.append(fid)
    return out


def cited_facts_digest(resume: dict[str, Any], facts_by_id: dict[str, dict[str, Any]]) -> str:
    """Hash of the current rows of every fact the resume cites (None for one no longer
    verified and resume-visible): the content a re-render prints from the database."""
    rows = [[fid, facts_by_id.get(fid)] for fid in _cited_ids(resume)]
    blob = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _created_day(row: Resume) -> date:
    created = row.created_at
    if created is None:
        return datetime.now(UTC).date()
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return created.astimezone(UTC).date()


def _pdf_inputs(
    session: Session, user_id: uuid.UUID | str, resume_id: str
) -> tuple[Resume, dict[str, Any], dict[str, dict[str, Any]], str]:
    row = _row(session, user_id, resume_id)
    if row is None:
        raise ResumeNotFound()
    resume = resume_dict(row)
    facts, _ = _load_facts(session, row.user_id)
    facts_by_id = {f["id"]: f for f in facts}
    etag = pdf_etag(
        resume["id"],
        contact_version(session, row.user_id),
        row.template,
        cited_facts_digest(resume, facts_by_id),
    )
    return row, resume, facts_by_id, etag


def resume_pdf_etag(session: Session, user_id: uuid.UUID | str, resume_id: str) -> str:
    """The PDF ETag without rendering (to answer ``If-None-Match`` with 304 cheaply).

    Raises ResumeNotFound."""
    return _pdf_inputs(session, user_id, resume_id)[3]


def resume_pdf(
    session: Session,
    user_id: uuid.UUID | str,
    resume_id: str,
    *,
    today: date | None = None,
) -> tuple[bytes, str]:
    """Render a stored resume to PDF now (never stored) with the current contact header.

    The render is pinned to the resume: its page ceiling is the one it was made for (not its
    page count), and experience is counted at its ``created_at`` date (``today`` overrides that
    date, for tests). The ETag covers the cited facts' current rows, the contact version and
    the renderer version, so anything that can change the PDF changes the tag.

    Returns ``(pdf_bytes, etag)``. Raises ResumeNotFound; app.render.UnverifiedFactError when
    a cited fact is no longer verified (create a new resume); PageLimitExceeded;
    RendererUnavailable.
    """
    row, resume, facts_by_id, etag = _pdf_inputs(session, user_id, resume_id)
    day = today or _created_day(row)
    cited = [
        facts_by_id[fid]
        for fid in _cited_ids(resume)
        if fid in facts_by_id and facts_by_id[fid].get("type") == "role"
    ]
    contact = load_contact(session, row.user_id)
    result = render_resume_pdf(
        resume,
        facts_by_id,
        contact,
        row.template,
        max_pages=_stored_max_pages(row.job_ref),
        experience_months=employment_months(cited, day),
        today=day,
    )
    return result.pdf, etag
