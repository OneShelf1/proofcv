"""`applypilot draft`: one application draft from ProofCV, every claim citing a verified fact."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .citations import resume_fact_ids, template_letter, verify_citations
from .client import ProofCVClient, ProofCVError, base_url_problem
from .jobpulse import AUDIENCES, fetch_job, job_audience, job_skills

SUGGESTION_REASON = "job asked for it"
FROM_APP = "applypilot"
SUPPORTED_AI_PROVIDERS = ("none",)
# contracts/schemas/job.schema.json: 'jp_' followed by a lowercase, hyphenated slug.
JOB_ID_RE = re.compile(r"^jp_[a-z0-9]+(-[a-z0-9]+)*$")
# <applypilot-stub>/drafts, whatever the current directory. Only this folder is git-ignored.
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[2] / "drafts"
DRAFT_FILES = ("resume.pdf", "cover_letter.md", "form_answers.json", "application.json")

# A gap is sent as a skill suggestion only if it reads like a skill, not a requirement such as
# "2+ years backend experience" or "B.Tech in CS".
NOT_A_SKILL_RE = re.compile(
    r"\d|\b(years?|yrs?|experience|degree|b\.?\s?tech|m\.?\s?tech|b\.?e|bachelor'?s?|master'?s?|"
    r"mba|ph\.?d|graduate|graduation|diploma|cgpa|gpa|percent(age)?|certifi\w*|"
    r"qualification|equivalent)\b",
    re.IGNORECASE,
)
MAX_SKILL_WORDS = 4


class ConfigError(ValueError):
    """Missing or invalid configuration."""


class DraftWrittenWithWarnings(Exception):
    """The draft was written, but a non-essential step (the gap suggestion) failed."""

    def __init__(self, message: str, record: dict[str, Any]) -> None:
        super().__init__(message)
        self.record = record


@dataclass(frozen=True)
class Settings:
    base_url: str
    api_key: str
    answers_key: str | None = None
    ai_provider: str = "none"
    jobpulse_base_url: str | None = None
    jobpulse_api_key: str | None = None

    @property
    def jobpulse_enabled(self) -> bool:
        return bool(self.jobpulse_base_url and self.jobpulse_api_key)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def get(name: str) -> str:
            return env.get(name, "").strip()

        base_url, api_key = get("PROOFCV_BASE_URL"), get("PROOFCV_API_KEY")
        required = (("PROOFCV_BASE_URL", base_url), ("PROOFCV_API_KEY", api_key))
        missing = [name for name, value in required if not value]
        if missing:
            raise ConfigError("missing environment variable(s): " + ", ".join(missing))
        if problem := base_url_problem(base_url):
            raise ConfigError(f"PROOFCV_BASE_URL {problem}")

        ai_provider = get("AI_PROVIDER").lower() or "none"
        if ai_provider not in SUPPORTED_AI_PROVIDERS:
            raise ConfigError(
                f"AI_PROVIDER={ai_provider} is not implemented in the ApplyPilot stub; use none"
            )

        answers_key = get("PROOFCV_ANSWERS_KEY") or None
        if answers_key and answers_key == api_key:
            raise ConfigError(
                "PROOFCV_ANSWERS_KEY must be a separate key from PROOFCV_API_KEY: "
                "the main key never requests /answers"
            )

        jp_url, jp_key = get("JOBPULSE_BASE_URL") or None, get("JOBPULSE_API_KEY") or None
        if bool(jp_url) != bool(jp_key):
            raise ConfigError("set both JOBPULSE_BASE_URL and JOBPULSE_API_KEY, or neither")
        if jp_url and (problem := base_url_problem(jp_url)):
            raise ConfigError(f"JOBPULSE_BASE_URL {problem}")
        return cls(base_url, api_key, answers_key, ai_provider, jp_url, jp_key)


def looks_like_skill(value: str) -> bool:
    words = value.split()
    return 0 < len(words) <= MAX_SKILL_WORDS and not NOT_A_SKILL_RE.search(value)


def first_skill_gap(gaps: Any, job_skills: Collection[str] = ()) -> str | None:
    """Return one gap worth suggesting as a skill, or None.

    Gaps follow tailor_output.schema.json: ``{skill, reason}``, where ``skill`` is "the
    requirement as the job states it" and may be a sentence rather than a skill. A gap that
    matches one of the JobPulse job's listed skills wins; otherwise the first gap that reads like
    a skill. Plain-string gaps get the same filter.
    """
    values: list[str] = []
    for gap in gaps or []:
        value = gap.get("skill") if isinstance(gap, dict) else gap
        if isinstance(value, str) and value.strip():
            values.append(" ".join(value.split()))
    listed = {s.strip().lower() for s in job_skills}
    for value in values:
        if value.lower() in listed:
            return value
    for value in values:
        if looks_like_skill(value):
            return value
    return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _stderr(message: str) -> None:
    print(message, file=sys.stderr)


def _archive_previous(job_dir: Path) -> Path:
    """Move the previous draft into history/<its created_at>/ so its record is kept."""
    stamp = ""
    try:
        old = json.loads((job_dir / "application.json").read_text(encoding="utf-8"))
        stamp = re.sub(r"[^0-9A-Za-z]", "", str(old.get("created_at") or ""))
    except (OSError, ValueError, AttributeError):
        pass
    stamp = stamp or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = job_dir / "history" / stamp
    n = 1
    while target.exists():
        n += 1
        target = job_dir / "history" / f"{stamp}-{n}"
    target.mkdir(parents=True)
    for name in DRAFT_FILES:
        if (job_dir / name).exists():
            shutil.move(str(job_dir / name), str(target / name))
    return target


def run_draft(
    job_id: str,
    *,
    audience: str | None = None,
    max_pages: int,
    settings: Settings,
    out_dir: Path = DEFAULT_OUT_DIR,
    force: bool = False,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] | None = None,
    echo: Callable[[str], None] = print,
    warn: Callable[[str], None] = _stderr,
) -> dict[str, Any]:
    """Run steps 1-6 and return the application record written to application.json.

    ``audience`` overrides the JobPulse job's ``company.type``; one of the two is required.

    Raises ConfigError / JobUnavailable / HonestyCheckFailed / ProofCVError / JobPulseError /
    CitationError before anything is written. If only the gap suggestion fails, the draft is
    still written (with the error in application.json) and DraftWrittenWithWarnings is raised.
    """
    if not JOB_ID_RE.match(job_id):
        raise ConfigError(f"invalid job id {job_id!r} (expected jp_ and a lowercase slug)")
    if audience is not None and audience not in AUDIENCES:
        raise ConfigError(f"audience must be one of {', '.join(AUDIENCES)}")
    if max_pages not in (1, 2):
        raise ConfigError("max_pages must be 1 or 2")
    if not audience and not settings.jobpulse_enabled:
        raise ConfigError(
            "no audience: pass --audience, or set JOBPULSE_BASE_URL and JOBPULSE_API_KEY "
            "so it is read from the job"
        )

    job_dir = out_dir / job_id
    if (job_dir / "application.json").exists() and not force:
        raise ConfigError(
            f"a draft already exists in {job_dir}; pass --force to keep it in history/ and "
            "draft again (each run creates a new resume and counts toward the daily quota)"
        )

    # 0. The job, from JobPulse: its audience, its status and its listed skills.
    job: dict[str, Any] | None = None
    audience_source = "--audience"
    if settings.jobpulse_enabled:
        job = fetch_job(
            settings.jobpulse_base_url or "",
            settings.jobpulse_api_key or "",
            job_id,
            transport=transport,
        )
        from_job = job_audience(job)
        if audience and from_job and audience != from_job:
            echo(f"Using --audience {audience} instead of the job's company type {from_job}.")
        elif not audience:
            if not from_job:
                raise ConfigError(
                    f"JobPulse job {job_id} has no usable company.type; pass --audience"
                )
            audience, audience_source = from_job, "jobpulse company.type"
    assert audience is not None
    listed_skills = job_skills(job) if job else []

    with ProofCVClient(
        settings.base_url, settings.api_key, transport=transport, sleep=sleep
    ) as api:
        # 1. Tailored resume. A 422 honesty failure raises before anything is written.
        resume = api.create_resume(job_id=job_id, audience=audience, max_pages=max_pages)
        resume_id = str(resume.get("id") or "")  # checked before use in any URL
        echo(f"Resume {resume_id} created (profile version {resume.get('profile_version')}).")
        try:
            # 2. The PDF.
            pdf, etag = api.get_resume_pdf(resume_id)

            # 3. Cover letter from verified facts, checked before it is saved.
            facts = api.list_facts()
            letter = template_letter(resume, facts)
            cited = verify_citations(letter, facts)

            # 5. Private form answers, only with the separate answers:read key. Optional: a
            #    401/403 skips them rather than losing the draft.
            answers = None
            answers_skipped = None
            if settings.answers_key:
                with ProofCVClient(
                    settings.base_url, settings.answers_key, transport=transport, sleep=sleep
                ) as answers_api:
                    try:
                        answers = answers_api.get_answers()
                    except ProofCVError as exc:
                        if exc.status_code not in (401, 403):
                            raise
                        answers_skipped = str(exc)
                        warn(f"Warning: form answers skipped: {exc}")
            else:
                echo("PROOFCV_ANSWERS_KEY not set: skipping form answers.")
        except Exception:
            warn(
                f"Resume {resume_id} was created in ProofCV (it counts toward the daily quota), "
                "but the draft was not finished and nothing was written."
            )
            raise

        # 4. At most one gap goes back to ProofCV as a pending suggestion.
        suggestion_record = None
        skill = first_skill_gap(resume.get("gaps"), listed_skills)
        if skill:
            suggestion_record = {"skill": skill, "reason": SUGGESTION_REASON}
            try:
                suggestion, http_status = api.create_suggestion(
                    fact={"type": "skill", "text": skill, "skills": [skill]},
                    reason=SUGGESTION_REASON,
                    from_app=FROM_APP,
                )
            except ProofCVError as exc:
                suggestion_record.update(
                    id=None, status=None, http_status=exc.status_code or None, error=str(exc)
                )
                warn(f"Warning: the gap suggestion for '{skill}' failed: {exc}")
            else:
                status = suggestion.get("status")  # as returned; never assumed
                suggestion_record.update(
                    id=suggestion.get("id"), status=status, http_status=http_status
                )
                echo(
                    f"Gap '{skill}' sent to ProofCV as suggestion {suggestion.get('id')} "
                    f"(HTTP {http_status}, status: {status}). The candidate decides; "
                    "ApplyPilot never adds facts."
                )
                if status != "pending":
                    warn(f"Warning: ProofCV reported suggestion status {status!r}, not 'pending'.")

    # Write everything only after every required step has passed.
    archived = _archive_previous(job_dir) if (job_dir / "application.json").exists() else None
    job_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = job_dir / "resume.pdf"
    pdf_path.write_bytes(pdf)
    letter_path = job_dir / "cover_letter.md"
    letter_bytes = letter.encode("utf-8")
    letter_path.write_bytes(letter_bytes)

    answers_record: dict[str, Any] | None = None
    if answers is not None:
        answers_path = job_dir / "form_answers.json"
        _write_json(answers_path, answers)
        answers_record = {
            "path": str(answers_path),
            "fields": sorted(answers) if isinstance(answers, dict) else [],
        }
    elif answers_skipped:
        answers_record = {"skipped": answers_skipped}

    # 6. Proof of exactly what was sent.
    record: dict[str, Any] = {
        "job_id": job_id,
        "created_at": _utc_now(),
        "proofcv_api": api.api_root,
        "resume_id": resume_id,
        "profile_version": resume.get("profile_version"),
        "audience": audience,
        "audience_source": audience_source,
        "max_pages": max_pages,
        "resume": {
            "template": resume.get("template"),
            "page_count": resume.get("page_count"),
            "created_at": resume.get("created_at"),
            "pdf_path": str(pdf_path),
            "pdf_etag": etag,
            "pdf_sha256": _sha256(pdf),
        },
        "resume_fact_ids": resume_fact_ids(resume),
        "cover_letter": {
            "path": str(letter_path),
            "ai_provider": settings.ai_provider,
            "sha256": _sha256(letter_bytes),
        },
        "fact_ids_cited": cited,
        "suggestion_id": suggestion_record.get("id") if suggestion_record else None,
        "suggestion": suggestion_record,
        "form_answers": answers_record,
        "previous_draft": str(archived) if archived else None,
    }
    _write_json(job_dir / "application.json", record)
    echo(f"Draft written to {job_dir}/ ({len(cited)} facts cited).")
    if suggestion_record and suggestion_record.get("error"):
        raise DraftWrittenWithWarnings(
            f"draft written to {job_dir}/, but the gap suggestion failed: "
            f"{suggestion_record['error']}",
            record,
        )
    return record
