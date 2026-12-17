"""JobPulse client (the real app or ``jobpulse-stub/``).

Contract: ``contracts/schemas/job.schema.json``.

Only job ads are read from JobPulse; nothing about the candidate is ever sent to it. The API key
is sent as a Bearer header and never logged or put into an error message.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.tailor.errors import JobClosed, JobExpired, JobNotFound, JobPulseUnavailable

logger = logging.getLogger("proofcv.tailor.jobs")

JOB_ID_RE = re.compile(r"^jp_[a-z0-9]+(-[a-z0-9]+)*$")
JOB_STATUSES = frozenset({"open", "closed", "expired"})
AUDIENCES = frozenset({"startup", "gcc", "mnc", "government"})
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

_REQUIRED_STR = ("id", "title", "description", "posted_at", "status", "source_url")


def valid_job(data: Any) -> bool:
    """A lenient shape check of one job (required fields and their types)."""
    if not isinstance(data, dict):
        return False
    if any(not isinstance(data.get(key), str) for key in _REQUIRED_STR):
        return False
    if not JOB_ID_RE.fullmatch(data["id"]) or data["status"] not in JOB_STATUSES:
        return False
    company = data.get("company")
    if not isinstance(company, dict) or not isinstance(company.get("name"), str):
        return False
    for key in ("must_have_skills", "nice_to_have_skills"):
        items = data.get(key)
        if not isinstance(items, list) or any(not isinstance(i, str) for i in items):
            return False
    return True


class JobPulseClient:
    """``get_job(job_id)`` and ``list_jobs(...)`` against ``settings.jobpulse_base_url``."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.Client | None = None,
        timeout: httpx.Timeout | float = DEFAULT_TIMEOUT,
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._timeout = timeout

    # -- transport -----------------------------------------------------------------------------

    def _get(self, path: str, params: dict[str, str] | None = None) -> httpx.Response:
        base = (self.settings.jobpulse_base_url or "").strip().rstrip("/")
        key = self.settings.jobpulse_api_key
        secret = key.get_secret_value().strip() if key is not None else ""
        if not base or not secret:
            raise JobPulseUnavailable("JobPulse is not configured.")
        headers = {"Authorization": f"Bearer {secret}", "Accept": "application/json"}
        url = base + path
        try:
            if self._client is not None:
                return self._client.get(url, headers=headers, params=params, timeout=self._timeout)
            with httpx.Client(timeout=self._timeout) as client:
                return client.get(url, headers=headers, params=params)
        except httpx.HTTPError as exc:
            logger.warning("JobPulse request failed: %s", type(exc).__name__)
            raise JobPulseUnavailable() from None

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            raise JobPulseUnavailable("JobPulse returned a body that is not JSON.") from None

    # -- API -----------------------------------------------------------------------------------

    def get_job(self, job_id: str, *, require_open: bool = True) -> dict[str, Any]:
        """One job (job.schema.json).

        Raises :class:`JobNotFound` (unknown or malformed id), :class:`JobClosed` /
        :class:`JobExpired` (unless ``require_open=False``) and :class:`JobPulseUnavailable`
        (not configured, network error, 401/5xx, or a body that is not a job).
        """
        if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id):
            raise JobNotFound(str(job_id)[:80])
        response = self._get(f"/api/v1/jobs/{job_id}")
        if response.status_code == 404:
            raise JobNotFound(job_id)
        if response.status_code != 200:
            logger.warning("JobPulse returned HTTP %d for a job", response.status_code)
            raise JobPulseUnavailable(f"JobPulse returned HTTP {response.status_code}.")
        data = self._json(response)
        if not valid_job(data) or data["id"] != job_id:
            raise JobPulseUnavailable("JobPulse returned a job in an unexpected shape.")
        if require_open:
            if data["status"] == "closed":
                raise JobClosed(job_id)
            if data["status"] == "expired":
                raise JobExpired(job_id)
        return data

    def list_jobs(
        self,
        status: str | None = "open",
        audience: str | None = None,
        q: str | None = None,
    ) -> list[dict[str, Any]]:
        """Jobs from ``GET /api/v1/jobs`` (first page; jobs in an unexpected shape are skipped)."""
        params: dict[str, str] = {}
        if status is not None:
            if status not in JOB_STATUSES:
                raise ValueError("status must be open, closed or expired")
            params["status"] = status
        if audience is not None:
            if audience not in AUDIENCES:
                raise ValueError("audience must be startup, gcc, mnc or government")
            params["audience"] = audience
        if q is not None and q.strip():
            params["q"] = q.strip()[:200]
        response = self._get("/api/v1/jobs", params or None)
        if response.status_code != 200:
            logger.warning("JobPulse returned HTTP %d for the job list", response.status_code)
            raise JobPulseUnavailable(f"JobPulse returned HTTP {response.status_code}.")
        data = self._json(response)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise JobPulseUnavailable("JobPulse returned a job list in an unexpected shape.")
        jobs = [item for item in items if valid_job(item)]
        if len(jobs) != len(items):
            logger.warning("skipped %d malformed JobPulse jobs", len(items) - len(jobs))
        return jobs
