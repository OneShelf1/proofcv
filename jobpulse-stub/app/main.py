"""Stand-in JobPulse jobs API.

The real JobPulse app (assignment 2) does not exist yet. This stub serves a fixed set of
fictional Indian job postings with the same JSON contract, so ProofCV can be built and
demoed against it.

Contract (all under /api/v1, Bearer key):
    GET /api/v1/jobs            -> {"data": [job, ...], "next_cursor": null}
        ?status=open|closed|expired
        ?audience=startup|gcc|mnc|government   (matches company.type)
        ?q=<text>                              (case-insensitive search)
    GET /api/v1/jobs/{id}       -> job, or 404 {"error": "not_found"}
    GET /health                 -> {"status": "ok"} (no auth)

Without a valid key every /api/v1 route returns 401 {"error": "unauthorized"}.
"""

from __future__ import annotations

import hmac
import json
import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from starlette.exceptions import HTTPException as StarletteHTTPException

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "jobs.json"
DEV_DEFAULT_KEY = "dev-jobpulse-key"

CompanyType = Literal["startup", "gcc", "mnc", "government"]
RemoteMode = Literal["onsite", "hybrid", "remote"]
JobStatus = Literal["open", "closed", "expired"]


class Company(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    type: CompanyType
    city: str


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cities: list[str] = Field(min_length=1)
    remote: RemoteMode


class ExperienceYears(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: int = Field(ge=0)
    max: int = Field(ge=0)


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^jp_[a-z0-9-]+$")
    title: str
    company: Company
    location: Location
    experience_years: ExperienceYears
    description: str
    must_have_skills: list[str]
    nice_to_have_skills: list[str]
    posted_at: str
    status: JobStatus
    source_url: str


class JobList(BaseModel):
    data: list[Job]
    next_cursor: str | None = None


_jobs_adapter = TypeAdapter(list[Job])


@lru_cache(maxsize=1)
def load_jobs() -> tuple[Job, ...]:
    """Load and validate the job file once; newest first."""
    raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    jobs = _jobs_adapter.validate_python(raw)
    return tuple(sorted(jobs, key=lambda j: _parse_utc(j.posted_at), reverse=True))


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------- auth


def configured_keys() -> list[str]:
    """Keys from JOBPULSE_API_KEYS; the dev key only when JOBPULSE_ENV=dev and none are set.

    Read on every request so a key rotation in the environment needs no code change.
    With no keys configured every request is refused (fail closed).
    """
    keys = [k.strip() for k in os.environ.get("JOBPULSE_API_KEYS", "").split(",") if k.strip()]
    if not keys and os.environ.get("JOBPULSE_ENV", "").strip().lower() == "dev":
        keys = [DEV_DEFAULT_KEY]
    return keys


class UnauthorizedError(Exception):
    pass


class NotFoundError(Exception):
    pass


_bearer = HTTPBearer(auto_error=False)


def require_api_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError
    presented = credentials.credentials.encode("utf-8")
    matched = False
    # Compare against every key without short-circuiting, in constant time per key.
    for key in configured_keys():
        if hmac.compare_digest(presented, key.encode("utf-8")):
            matched = True
    if not matched:
        raise UnauthorizedError


# ---------------------------------------------------------------- app

app = FastAPI(
    title="JobPulse (stub)",
    version="0.1.0",
    description="Stand-in for the JobPulse jobs API. All companies and jobs are fictional.",
)


@app.exception_handler(UnauthorizedError)
async def _unauthorized(_: Request, __: UnauthorizedError) -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"error": "unauthorized"},
        headers={"WWW-Authenticate": "Bearer"},
    )


@app.exception_handler(NotFoundError)
async def _not_found(_: Request, __: NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "not_found"})


@app.exception_handler(StarletteHTTPException)
async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = "not_found" if exc.status_code == 404 else "http_error"
    return JSONResponse(status_code=exc.status_code, content={"error": code})


@app.exception_handler(RequestValidationError)
async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
    fields = [".".join(str(p) for p in err.get("loc", ())) for err in exc.errors()]
    return JSONResponse(status_code=422, content={"error": "invalid_request", "fields": fields})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _matches_query(job: Job, needle: str) -> bool:
    haystack = " ".join(
        [
            job.title,
            job.company.name,
            job.company.city,
            job.description,
            *job.location.cities,
            *job.must_have_skills,
            *job.nice_to_have_skills,
        ]
    ).lower()
    return all(term in haystack for term in needle.lower().split())


@app.get(
    "/api/v1/jobs",
    response_model=JobList,
    dependencies=[Depends(require_api_key)],
)
def list_jobs(
    status: Annotated[JobStatus | None, Query()] = None,
    audience: Annotated[CompanyType | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> JobList:
    jobs = list(load_jobs())
    if status is not None:
        jobs = [j for j in jobs if j.status == status]
    if audience is not None:
        jobs = [j for j in jobs if j.company.type == audience]
    if q and q.strip():
        jobs = [j for j in jobs if _matches_query(j, q)]
    return JobList(data=jobs, next_cursor=None)


@app.get(
    "/api/v1/jobs/{job_id}",
    response_model=Job,
    dependencies=[Depends(require_api_key)],
)
def get_job(job_id: str) -> Job:
    for job in load_jobs():
        if job.id == job_id:
            return job
    raise NotFoundError
