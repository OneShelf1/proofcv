"""Read one job from JobPulse (or the jobpulse-stub) to learn its audience and skills.

Contract: ``contracts/schemas/job.schema.json``. GET /api/v1/jobs/{id} with a Bearer key returns the
job, or 404 ``{"error": "not_found"}``. The key is never logged or included in error messages.
"""

from __future__ import annotations

from typing import Any

import httpx

from .client import USER_AGENT, JobUnavailable, api_root

AUDIENCES = ("startup", "gcc", "mnc", "government")


class JobPulseError(Exception):
    """A JobPulse call failed or returned an unusable job."""


def fetch_job(
    base_url: str,
    api_key: str,
    job_id: str,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Return the job. Raises JobUnavailable if it is closed or expired, JobPulseError otherwise."""
    try:
        root = api_root(base_url)
    except ValueError as exc:
        raise JobPulseError(f"JOBPULSE_BASE_URL: {exc}") from exc
    path = f"/jobs/{job_id}"  # job_id is already checked against the contract pattern
    try:
        with httpx.Client(
            base_url=root,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            timeout=timeout,
            transport=transport,
        ) as http:
            resp = http.get(path)
    except httpx.HTTPError as exc:
        raise JobPulseError(f"could not reach JobPulse ({type(exc).__name__})") from exc

    if resp.status_code == 401:
        raise JobPulseError("GET JobPulse job: 401, JobPulse rejected JOBPULSE_API_KEY")
    if resp.status_code == 404:
        raise JobPulseError(f"JobPulse has no job {job_id}")
    if not resp.is_success:
        raise JobPulseError(f"GET JobPulse job {job_id}: HTTP {resp.status_code}")
    try:
        job = resp.json()
    except ValueError as exc:
        raise JobPulseError(f"JobPulse returned non-JSON for job {job_id}") from exc
    if not isinstance(job, dict):
        raise JobPulseError(f"JobPulse returned an unexpected shape for job {job_id}")

    status = job.get("status")
    if status in ("closed", "expired"):
        raise JobUnavailable(
            0, f"JobPulse job {job_id} is {status}; no resume was requested", job
        )
    return job


def job_audience(job: dict[str, Any]) -> str | None:
    company = job.get("company")
    audience = company.get("type") if isinstance(company, dict) else None
    return audience if audience in AUDIENCES else None


def job_skills(job: dict[str, Any]) -> list[str]:
    skills: list[str] = []
    for key in ("must_have_skills", "nice_to_have_skills"):
        value = job.get(key)
        if isinstance(value, list):
            skills.extend(s for s in value if isinstance(s, str) and s.strip())
    return skills
