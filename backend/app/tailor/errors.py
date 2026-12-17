"""Errors raised by tailoring. Messages are safe to show and to log (job ids only, no facts)."""

from __future__ import annotations

from typing import Any

from app.render.errors import PageLimitExceeded

__all__ = [
    "GapOnResume",
    "HonestyFailed",
    "InvalidTailorRequest",
    "JobClosed",
    "JobError",
    "JobExpired",
    "JobNotFound",
    "JobPulseUnavailable",
    "PageLimitExceeded",
    "RenderCheckFailed",
    "ResumeNotFound",
    "TailorError",
]


class TailorError(Exception):
    """Base class for tailoring errors."""


class InvalidTailorRequest(TailorError, ValueError):  # noqa: N818 - name fixed by the shared interface
    """The request is malformed (both or neither of job_id/job_description, bad audience...)."""


class JobError(TailorError):
    def __init__(self, job_id: str, message: str):
        super().__init__(message)
        self.job_id = job_id


class JobNotFound(JobError, LookupError):  # noqa: N818 - name fixed by the shared interface
    """JobPulse has no job with this id (HTTP 404 ``job_not_found``)."""

    def __init__(self, job_id: str):
        super().__init__(job_id, f"JobPulse has no job with id {job_id}.")


class JobClosed(JobError):  # noqa: N818 - name fixed by the shared interface
    """The JobPulse job is closed (HTTP 409 ``job_closed``)."""

    def __init__(self, job_id: str):
        super().__init__(job_id, f"JobPulse job {job_id} is closed; no resume was created.")


class JobExpired(JobError):  # noqa: N818 - name fixed by the shared interface
    """The JobPulse job has expired (HTTP 422 ``job_expired``)."""

    def __init__(self, job_id: str):
        super().__init__(job_id, f"JobPulse job {job_id} has expired; no resume was created.")


class JobPulseUnavailable(TailorError):  # noqa: N818 - name fixed by the shared interface
    """JobPulse could not be reached or answered badly (HTTP 502 ``upstream_unavailable``)."""

    def __init__(self, message: str = "JobPulse did not respond; try again later."):
        super().__init__(message)


class HonestyFailed(TailorError):  # noqa: N818 - name fixed by the shared interface
    """No honest resume could be built (HTTP 422 ``honesty_check_failed``). Nothing is stored."""

    def __init__(self, report: dict[str, Any], message: str | None = None):
        super().__init__(
            message or "No line of the draft passed the honesty checks; no resume was created."
        )
        self.report = report


class ResumeNotFound(TailorError, LookupError):  # noqa: N818 - name fixed by the shared interface
    """No resume with this id for this candidate (or a malformed id): HTTP 404."""

    def __init__(self) -> None:
        super().__init__("No such resume.")


class RenderCheckFailed(TailorError):  # noqa: N818 - name fixed by the shared interface
    """The rendered PDF failed the ATS round-trip. ``problems`` name sections, never text."""

    def __init__(self, problems: list[str]):
        super().__init__("The rendered PDF failed the ATS round-trip check.")
        self.problems = list(problems)


class GapOnResume(TailorError, AssertionError):  # noqa: N818 - name fixed by the shared interface
    """Invariant broken: a gap skill reached a resume line. Never expected; fails closed."""
