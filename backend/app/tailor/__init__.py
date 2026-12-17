"""Tailoring (phase 4): one honest, immutable resume per job from the verified profile.

- :mod:`app.tailor.jobs`: ``JobPulseClient(settings).get_job(job_id)`` / ``.list_jobs(...)``.
- :mod:`app.tailor.profile`: ``current_profile_version(session, user_id) -> int``.
- :mod:`app.tailor.service`: ``tailor_resume``, ``get_resume``, ``list_resumes``,
  ``resume_pdf``, ``resume_pdf_etag``, ``resume_etag``.
- :mod:`app.tailor.builder`: ``tailor_core`` (no database).
"""

from app.tailor.errors import (
    GapOnResume,
    HonestyFailed,
    InvalidTailorRequest,
    JobClosed,
    JobExpired,
    JobNotFound,
    JobPulseUnavailable,
    PageLimitExceeded,
    RenderCheckFailed,
    ResumeNotFound,
    TailorError,
)
from app.tailor.jobs import JobPulseClient
from app.tailor.profile import current_profile_version
from app.tailor.service import (
    get_resume,
    list_resumes,
    pdf_etag,
    resolve_job,
    resume_etag,
    resume_pdf,
    resume_pdf_etag,
    tailor_resume,
    tailor_resume_detailed,
)

__all__ = [
    "GapOnResume",
    "HonestyFailed",
    "InvalidTailorRequest",
    "JobClosed",
    "JobExpired",
    "JobNotFound",
    "JobPulseClient",
    "JobPulseUnavailable",
    "PageLimitExceeded",
    "RenderCheckFailed",
    "ResumeNotFound",
    "TailorError",
    "current_profile_version",
    "get_resume",
    "list_resumes",
    "pdf_etag",
    "resolve_job",
    "resume_etag",
    "resume_pdf",
    "resume_pdf_etag",
    "tailor_resume",
    "tailor_resume_detailed",
]
