"""Public ``/api/v1`` routes (``openapi.yaml``): 8 operations, Bearer API keys with scopes.

Auth, the 30/min limit and scope checks come from :func:`app.security.deps.authenticate_api_key`
(401 -> 429 -> 403). Its HTTPExceptions hold contract bodies, which the app's error handler
passes through unchanged on /api/v1 (``insufficient_scope`` with ``required``).

Privacy: contact values appear only in ``GET /profile`` for a key with ``contact:read`` (and in
the rendered PDF header, per the contract). Every other string passes through
:func:`app.ai.redact.redact_value`. Answers (CTC, notice period) appear only in ``GET /answers``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.redact import redact_value
from app.db.models import ProfileVersion, User
from app.db.session import get_session
from app.domain import AIUnavailable, ContactInfo
from app.privacy.export import iso
from app.render import (
    PageLimitExceeded,
    RenderError,
    UnverifiedFactError,
    render_resume_pdf,
)
from app.security import ratelimit
from app.security.answers import load_answers
from app.security.contacts import contact_version, load_contact
from app.security.deps import ApiPrincipal, authenticate_api_key
from app.security.scopes import (
    ALL_SCOPES,
)
from app.services import suggestions as suggestion_svc
from app.services.profile import build_profile, public_fact, verified_facts
from app.tailor import service as tailor
from app.tailor.builder import employment_months
from app.tailor.errors import (
    HonestyFailed,
    InvalidTailorRequest,
    JobClosed,
    JobExpired,
    JobNotFound,
    JobPulseUnavailable,
    RenderCheckFailed,
    ResumeNotFound,
)
from app.tailor.profile import current_profile_version
from app.web.deps import get_ai_provider, get_jobs_client
from app.web.errors import ApiError, validation_error

logger = logging.getLogger("proofcv.api.v1")
router = APIRouter(prefix="/api/v1", tags=["api-v1"])

CACHE_PRIVATE = "private, no-cache"
NO_STORE = "no-store"
RESUMES_PER_DAY = 20
_bearer = HTTPBearer(auto_error=False)
_JOB_ERRORS = (JobNotFound, JobClosed, JobExpired, JobPulseUnavailable)


# --------------------------------------------------------------------------- auth


def require(*scopes: str):
    """Dependency: a valid key holding ``scopes`` (none for /meta), contract errors."""
    for scope in scopes:
        if scope not in ALL_SCOPES:
            raise ValueError(scope)

    def dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
        session: Session = Depends(get_session),
    ) -> ApiPrincipal:
        # HTTPExceptions carry contract bodies; app.web.errors passes them through on /api/v1.
        return authenticate_api_key(session, credentials, tuple(scopes))

    return dependency


def _json(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> Response:

    return JSONResponse(status_code=status, content=body, headers=headers)


def _matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    tags = [t.strip() for t in if_none_match.split(",")]
    return etag in tags or "*" in tags


# --------------------------------------------------------------------------- profile + facts


@router.get("/profile", tags=["profile"])
def get_profile(
    if_none_match: str | None = Header(default=None),
    principal: ApiPrincipal = Depends(require("profile:read")),
    session: Session = Depends(get_session),
):
    with_contact = principal.has("contact:read")
    profile = build_profile(session, principal.user_id, include_contact=with_contact)
    session.commit()  # a new profile_versions snapshot may have been flushed
    version = profile["profile_version"]
    if with_contact and "contact" in profile:
        etag = f'"prof-v{version}-c{contact_version(session, principal.user_id) or 0}"'
        cache = NO_STORE
    else:
        profile.pop("contact", None)
        etag = f'"prof-v{version}-nocontact"'
        cache = CACHE_PRIVATE
    headers = {"ETag": etag, "Vary": "Authorization", "Cache-Control": cache}
    if _matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    return _json(profile, 200, headers)


FactTypeParam = Literal[
    "role", "bullet", "skill", "education", "project", "certification", "award", "language"
]


@router.get("/facts", tags=["profile"])
def list_facts(
    type: FactTypeParam | None = Query(default=None),  # noqa: A002 - contract name
    skill: str | None = Query(default=None, min_length=1, max_length=100),
    principal: ApiPrincipal = Depends(require("profile:read")),
    session: Session = Depends(get_session),
):
    version = current_profile_version(session, principal.user_id)
    session.commit()
    facts = verified_facts(session, principal.user_id)
    if type is not None:
        facts = [f for f in facts if f["type"] == type]
    if skill is not None:
        needle = skill.casefold()
        facts = [f for f in facts if any(s.casefold() == needle for s in f["skills"])]
    facts.sort(key=lambda f: (f.get("created_at") or "", f["id"]), reverse=True)
    body = {"profile_version": version, "data": [public_fact(f) for f in facts]}
    # /facts has no contact:read variant: always redacted.
    body = redact_value(body, load_contact(session, principal.user_id))
    return _json(body, 200, {"Cache-Control": CACHE_PRIVATE, "Vary": "Authorization"})


# --------------------------------------------------------------------------- resumes


class ResumeCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str | None = Field(default=None, pattern=r"^jp_[a-z0-9]+(-[a-z0-9]+)*$")
    job_description: str | None = Field(default=None, min_length=50, max_length=20000)
    audience: Literal["startup", "gcc", "mnc", "government"]
    max_pages: Literal[1, 2] = 2


def _job_error(exc: Exception) -> ApiError:
    if isinstance(exc, JobNotFound):
        return ApiError(404, "job_not_found", "JobPulse has no job with that id.")
    if isinstance(exc, JobClosed):
        return ApiError(409, "job_closed", "The JobPulse job is closed; no resume was created.")
    if isinstance(exc, JobExpired):
        return ApiError(422, "job_expired", "The JobPulse job has expired; no resume was created.")
    return ApiError(502, "upstream_unavailable", "JobPulse did not respond; try again later.")


def _daily_limit(session: Session, key_id: uuid.UUID) -> None:
    """Count this attempt (committed, so a failed tailoring still counts) or 429."""
    try:
        ratelimit.reserve_daily_resume(session, key_id, limit=RESUMES_PER_DAY)
    except HTTPException as exc:
        detail = dict(exc.detail) if isinstance(exc.detail, dict) else {}
        wait = int(detail.get("retry_after_seconds") or 60)
        raise ApiError(
            429,
            "daily_resume_limit",
            f"Limit of {RESUMES_PER_DAY} new resumes per day reached.",
            retry_after_seconds=max(1, wait),
            headers={"Retry-After": str(max(1, wait))},
        ) from None


@router.post("/resumes", status_code=201, tags=["resumes"])
def create_resume(
    body: ResumeCreateRequest,
    principal: ApiPrincipal = Depends(require("resumes:write")),
    session: Session = Depends(get_session),
    provider: Any = Depends(get_ai_provider),
    jobs_client: Any = Depends(get_jobs_client),
):
    if (body.job_id is None) == (body.job_description is None):
        raise validation_error(
            "body",
            "job_id and job_description are mutually exclusive.",
            "Give exactly one of job_id or job_description.",
        )
    try:
        job = tailor.resolve_job(
            job_id=body.job_id, job_description=body.job_description, jobs_client=jobs_client
        )
    except InvalidTailorRequest as exc:
        raise validation_error("body", str(exc)) from None
    except _JOB_ERRORS as exc:
        raise _job_error(exc) from None

    _daily_limit(session, principal.key_id)
    try:
        resume = tailor.tailor_resume(
            session,
            principal.user_id,
            job_id=body.job_id,
            job_description=body.job_description,
            audience=body.audience,
            max_pages=body.max_pages,
            provider=provider,
            api_key_id=principal.key_id,
            jobs_client=jobs_client,
            resolved_job=job,
        )
    except HonestyFailed as exc:
        session.rollback()
        raise ApiError(
            422,
            "honesty_check_failed",
            "No line passed the honesty checks; no resume was created.",
            honesty_report=exc.report,
        ) from None
    except PageLimitExceeded:
        session.rollback()
        raise validation_error(
            "max_pages", "The resume does not fit the page limit.", "No resume was created."
        ) from None
    except InvalidTailorRequest as exc:
        session.rollback()
        raise validation_error("body", str(exc)) from None
    except (AIUnavailable, RenderCheckFailed, RenderError):
        session.rollback()
        logger.warning("resume creation failed during tailoring")
        raise ApiError(500, "internal_error", "Something went wrong; try again later.") from None
    session.commit()
    return _json(
        resume,
        201,
        {
            "Location": f"/api/v1/resumes/{resume['id']}",
            "ETag": tailor.resume_etag(resume),
            "Cache-Control": CACHE_PRIVATE,
        },
    )


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "No resume with that id.")


@router.get("/resumes/{resume_id}", tags=["resumes"])
def get_resume(
    resume_id: str,
    if_none_match: str | None = Header(default=None),
    principal: ApiPrincipal = Depends(require("resumes:read")),
    session: Session = Depends(get_session),
):
    if len(resume_id) > 64:
        raise _not_found()
    resume = tailor.get_resume(session, principal.user_id, resume_id)
    if resume is None:
        raise _not_found()
    etag = tailor.resume_etag(resume)
    headers = {"ETag": etag, "Cache-Control": CACHE_PRIVATE}
    if _matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    return _json(resume, 200, headers)


def _nocontact_etag(etag: str) -> str:
    return etag[:-1] + '-nocontact"' if etag.endswith('"') else etag + "-nocontact"


def _name_only_pdf(session: Session, user_id: uuid.UUID, resume_id: str) -> bytes:
    """The PDF for a key without ``contact:read``: the header carries the name only.

    Mirrors :func:`app.tailor.service.resume_pdf` with the contact cut down to the name, so no
    phone, email, city or link reaches the PDF.
    """
    row, resume, facts_by_id, _ = tailor._pdf_inputs(session, user_id, resume_id)  # noqa: SLF001
    day = tailor._created_day(row)  # noqa: SLF001
    cited = [
        facts_by_id[fid]
        for fid in tailor._cited_ids(resume)  # noqa: SLF001
        if fid in facts_by_id and facts_by_id[fid].get("type") == "role"
    ]
    stored = load_contact(session, row.user_id)
    contact = ContactInfo(name=stored.name if stored else None)
    result = render_resume_pdf(
        resume,
        facts_by_id,
        contact,
        row.template,
        max_pages=tailor._stored_max_pages(row.job_ref),  # noqa: SLF001
        experience_months=employment_months(cited, day),
        today=day,
    )
    return result.pdf


@router.get("/resumes/{resume_id}/pdf", tags=["resumes"])
def get_resume_pdf(
    resume_id: str,
    if_none_match: str | None = Header(default=None),
    principal: ApiPrincipal = Depends(require("resumes:read")),
    session: Session = Depends(get_session),
):
    if len(resume_id) > 64:
        raise _not_found()
    with_contact = principal.has("contact:read")
    try:
        etag = tailor.resume_pdf_etag(session, principal.user_id, resume_id)
        if not with_contact:
            etag = _nocontact_etag(etag)
        if _matches(if_none_match, etag):
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": CACHE_PRIVATE})
        if with_contact:
            pdf, etag = tailor.resume_pdf(session, principal.user_id, resume_id)
        else:
            pdf = _name_only_pdf(session, principal.user_id, resume_id)
    except (ResumeNotFound, UnverifiedFactError):
        raise _not_found() from None
    resume = tailor.get_resume(session, principal.user_id, resume_id)
    name = resume["id"] if resume else "resume"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "ETag": etag,
            "Cache-Control": CACHE_PRIVATE,
            "Content-Disposition": f'attachment; filename="resume-{name}.pdf"',
        },
    )


# --------------------------------------------------------------------------- answers


@router.get("/answers", tags=["answers"])
def get_answers(
    principal: ApiPrincipal = Depends(require("answers:read")),
    session: Session = Depends(get_session),
):
    answers = load_answers(session, principal.user_id)
    if answers is None:
        user = session.get(User, principal.user_id)
        body = {
            "notice_period_days": None,
            "current_ctc_lpa": None,
            "expected_ctc_lpa": None,
            "preferred_cities": [],
            "relocation": None,
            "work_authorization": None,
            "updated_at": iso(user.created_at if user else datetime.now(UTC)),
        }
    else:
        body = {**answers, "updated_at": iso(answers["updated_at"])}
    return _json(body, 200, {"Cache-Control": NO_STORE})


# --------------------------------------------------------------------------- suggestions


class SuggestedFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: FactTypeParam
    text: str = Field(min_length=1, max_length=1000)
    organization: str | None = None
    title: str | None = None
    start_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    end_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    metrics: list[dict[str, Any]] | None = None
    skills: list[str] | None = None


class SuggestionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact: SuggestedFact
    reason: str = Field(min_length=1, max_length=1000)
    from_app: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")


def _check_metrics(metrics: list[dict[str, Any]] | None) -> None:
    for i, metric in enumerate(metrics or []):
        ok = (
            set(metric) == {"value", "unit"}
            and isinstance(metric["value"], int | float)
            and not isinstance(metric["value"], bool)
            and isinstance(metric["unit"], str)
        )
        if not ok:
            raise validation_error(f"fact.metrics.{i}", "Each metric is {value: number, unit}.")


@router.post("/suggestions", status_code=202, tags=["suggestions"])
def create_suggestion(
    body: SuggestionCreateRequest,
    principal: ApiPrincipal = Depends(require("suggestions:write")),
    session: Session = Depends(get_session),
):
    _check_metrics(body.fact.metrics)
    fact = body.fact.model_dump(exclude_unset=True)
    try:
        suggestion = suggestion_svc.create_pending(
            session,
            principal.user_id,
            fact=fact,
            reason=body.reason,
            from_app=body.from_app,
            key_name=principal.key_name,
            api_key_id=principal.key_id,
        )
    except suggestion_svc.SuggestionInvalid as exc:
        session.rollback()
        raise validation_error(exc.field, str(exc)) from None
    session.commit()
    return _json(suggestion, 202, {"Cache-Control": CACHE_PRIVATE})


# --------------------------------------------------------------------------- meta


@router.get("/meta", tags=["meta"])
def get_meta(
    principal: ApiPrincipal = Depends(require()),
    session: Session = Depends(get_session),
):
    version = current_profile_version(session, principal.user_id)
    session.commit()
    updated = session.scalar(
        select(func.max(ProfileVersion.created_at)).where(
            ProfileVersion.user_id == principal.user_id
        )
    )
    if updated is None:
        user = session.get(User, principal.user_id)
        updated = user.created_at if user else datetime.now(UTC)
    return _json(
        {"profile_version": version, "updated_at": iso(updated), "api_version": "v1"},
        200,
        {"Cache-Control": CACHE_PRIVATE},
    )
