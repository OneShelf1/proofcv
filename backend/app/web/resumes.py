"""JobPulse jobs (proxied) and immutable, fact-cited resumes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.models import Resume, User
from app.domain import AIOutputInvalid, AIUnavailable
from app.render import PageLimitExceeded, RenderError, UnverifiedFactError
from app.tailor import service as tailor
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
from app.web.deps import (
    CACHE_PRIVATE,
    RESUMES_PER_DAY,
    current_user,
    get_ai_provider,
    get_db,
    get_jobs_client,
    respond,
)
from app.web.errors import ApiError, not_found, validation_error

logger = logging.getLogger("proofcv.web.resumes")
router = APIRouter()

JOB_ID_PATTERN = r"^jp_[a-z0-9]+(-[a-z0-9]+)*$"


class ResumeCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str | None = Field(default=None, pattern=JOB_ID_PATTERN)
    job_description: str | None = Field(default=None, min_length=50, max_length=20000)
    audience: Literal["startup", "gcc", "mnc", "government"]
    max_pages: Literal[1, 2] = 2


def _job_error(exc: Exception) -> ApiError:
    if isinstance(exc, JobNotFound):
        return ApiError(404, "job_not_found", str(exc))
    if isinstance(exc, JobClosed):
        return ApiError(409, "job_closed", str(exc))
    if isinstance(exc, JobExpired):
        return ApiError(422, "job_expired", str(exc))
    return ApiError(502, "upstream_unavailable", "JobPulse did not respond; try again later.")


_JOB_ERRORS = (JobNotFound, JobClosed, JobExpired, JobPulseUnavailable)


@router.get("/jobs", tags=["jobs"])
def list_jobs(
    cursor: str | None = Query(default=None, min_length=1, max_length=200),
    user: User = Depends(current_user),
    client: Any = Depends(get_jobs_client),
):
    try:
        jobs = client.list_jobs(status="open")
    except _JOB_ERRORS as exc:
        raise _job_error(exc) from None
    # JobPulse's list has no cursor yet: one page holds every open job.
    data = [] if cursor else [j for j in jobs if j.get("status") == "open"]
    return respond({"data": data, "next_cursor": None}, 200, CACHE_PRIVATE)


@router.get("/jobs/{job_id}", tags=["jobs"])
def get_job(
    job_id: str, user: User = Depends(current_user), client: Any = Depends(get_jobs_client)
):
    if len(job_id) > 200:
        raise ApiError(404, "job_not_found", "JobPulse has no job with that id.")
    try:
        job = client.get_job(job_id, require_open=False)
    except _JOB_ERRORS as exc:
        raise _job_error(exc) from None
    return respond(job, 200, CACHE_PRIVATE)


def _web_resumes_today(session: Session, user: User, now: datetime) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        session.scalar(
            select(func.count())
            .select_from(Resume)
            .where(
                Resume.user_id == user.id,
                Resume.api_key_id.is_(None),
                Resume.created_at >= start,
            )
        )
        or 0
    )


def _lock_daily_count(session: Session, user: User) -> None:
    """Serialise count-then-insert per user (transaction-scoped advisory lock), so parallel
    requests cannot exceed the daily limit."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"resume-daily:{user.id}"},
        )


@router.get("/resumes", tags=["resumes"])
def list_resumes(user: User = Depends(current_user), session: Session = Depends(get_db)):
    return respond({"data": tailor.list_resumes(session, user.id)}, 200, CACHE_PRIVATE)


@router.post("/resumes", status_code=201, tags=["resumes"])
def create_resume(
    body: ResumeCreateRequest,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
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

    now = datetime.now(UTC)
    _lock_daily_count(session, user)
    if _web_resumes_today(session, user, now) >= RESUMES_PER_DAY:
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        wait = max(1, int((tomorrow - now).total_seconds()))
        raise ApiError(
            429,
            "daily_resume_limit",
            f"Limit of {RESUMES_PER_DAY} new resumes per day reached.",
            retry_after_seconds=wait,
            headers={"Retry-After": str(wait)},
        )
    try:
        resume = tailor.tailor_resume(
            session,
            user.id,
            job_id=body.job_id,
            job_description=body.job_description,
            audience=body.audience,
            max_pages=body.max_pages,
            provider=provider,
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
    except (AIUnavailable, AIOutputInvalid):
        session.rollback()
        raise ApiError(
            502, "ai_unavailable", "The AI provider did not respond; no resume was created."
        ) from None
    except (RenderCheckFailed, RenderError):
        session.rollback()
        logger.warning("resume render failed")
        raise
    session.commit()
    return respond(
        resume,
        201,
        {
            "Location": f"/app/resumes/{resume['id']}",
            "ETag": tailor.resume_etag(resume),
            **CACHE_PRIVATE,
        },
    )


def _matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    tags = [t.strip() for t in if_none_match.split(",")]
    return etag in tags or "*" in tags


@router.get("/resumes/{resume_id}", tags=["resumes"])
def get_resume(
    resume_id: str,
    if_none_match: str | None = Header(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    resume = tailor.get_resume(session, user.id, resume_id)
    if resume is None:
        raise not_found()
    etag = tailor.resume_etag(resume)
    if _matches(if_none_match, etag):
        return Response(status_code=304, headers={"ETag": etag})
    return respond(resume, 200, {"ETag": etag, **CACHE_PRIVATE})


@router.get("/resumes/{resume_id}/pdf", tags=["resumes"])
def get_resume_pdf(
    resume_id: str,
    if_none_match: str | None = Header(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    try:
        etag = tailor.resume_pdf_etag(session, user.id, resume_id)
        if _matches(if_none_match, etag):
            return Response(status_code=304, headers={"ETag": etag})
        pdf, etag = tailor.resume_pdf(session, user.id, resume_id)
    except ResumeNotFound:
        raise not_found() from None
    except UnverifiedFactError:
        raise not_found(
            "This resume cites a fact that is no longer verified; create a new resume."
        ) from None
    resume = tailor.get_resume(session, user.id, resume_id)
    name = resume["id"] if resume else "resume"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "ETag": etag,
            "Content-Disposition": f'attachment; filename="resume-{name}.pdf"',
            **CACHE_PRIVATE,
        },
    )
