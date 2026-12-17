"""Helpers for the /app contract tests: the spec, schema validation, fakes."""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from app.domain import AIUnavailable

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_FILE = REPO_ROOT / "contracts" / "app-openapi.yaml"
JOBS_FILE = REPO_ROOT / "jobpulse-stub" / "data" / "jobs.json"
FIXTURES = REPO_ROOT / "fixtures" / "candidates"
SPEC_URI = "urn:proofcv:app-openapi"
PASSWORD = "correct-horse-battery-staple"  # noqa: S105 - test-only password


@lru_cache
def spec() -> dict[str, Any]:
    return yaml.safe_load(SPEC_FILE.read_text("utf-8"))


@lru_cache
def _registry() -> Registry:
    return Registry().with_resource(SPEC_URI, Resource(contents=spec(), specification=DRAFT202012))


def validator(schema_name: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": f"{SPEC_URI}#/components/schemas/{schema_name}"},
        registry=_registry(),
        format_checker=FormatChecker(),
    )


def assert_schema(body: Any, schema_name: str) -> None:
    errors = sorted(validator(schema_name).iter_errors(body), key=lambda e: list(e.path))
    assert not errors, f"{schema_name}: " + "; ".join(
        f"{list(e.path)}: {e.message[:200]}" for e in errors[:5]
    )


def operations() -> list[tuple[str, str, dict[str, Any]]]:
    """(method, path, operation) for every operation in the spec."""
    out = []
    for path, item in spec()["paths"].items():
        for method, op in item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                out.append((method, path, op))
    return out


def assert_error(response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, (response.status_code, response.text[:500])
    body = response.json()
    assert_schema(body, "Error")
    assert body["error"] == code, body
    return body


class FakeJobs:
    """Stands in for JobPulseClient with the stub's fictional jobs (no network)."""

    def __init__(self) -> None:
        self.jobs = {job["id"]: job for job in json.loads(JOBS_FILE.read_text("utf-8"))}

    def get_job(self, job_id: str, *, require_open: bool = True) -> dict[str, Any]:
        from app.tailor.errors import JobClosed, JobExpired, JobNotFound

        if job_id not in self.jobs:
            raise JobNotFound(job_id)
        job = copy.deepcopy(self.jobs[job_id])
        if require_open and job["status"] == "closed":
            raise JobClosed(job_id)
        if require_open and job["status"] == "expired":
            raise JobExpired(job_id)
        return job

    def list_jobs(self, status: str = "open", audience=None, q=None) -> list[dict[str, Any]]:
        return [copy.deepcopy(j) for j in self.jobs.values() if j["status"] == status]


class SpyProvider:
    """An AI provider that records everything it would send and never calls out.

    ``bind`` records the contact it was given. Every method records its text input, then
    raises AIUnavailable (like AI_PROVIDER=none) unless ``facts`` is set for extract_facts.
    """

    name = "spy"

    def __init__(self, facts: list[dict[str, Any]] | None = None) -> None:
        self.facts = facts
        self.bound: list[dict[str, Any]] = []
        self.sent: list[str] = []

    def bind(self, **context: Any) -> SpyProvider:
        self.bound.append(context)
        return self

    def _record(self, *values: Any) -> None:
        self.sent.append(json.dumps(values, default=str, ensure_ascii=False))

    def extract_facts(self, text: str, source_kind: str, **kw: Any) -> list[dict[str, Any]]:
        self._record(text, source_kind)
        if self.facts is None:
            raise AIUnavailable("spy: no AI")
        return copy.deepcopy(self.facts)

    def job_requirements(self, job_text: str, **kw: Any) -> dict[str, Any]:
        self._record(job_text)
        raise AIUnavailable("spy: no AI")

    def tailor(self, facts, job, audience, max_pages, **kw: Any) -> dict[str, Any]:
        self._record(facts, job)
        raise AIUnavailable("spy: no AI")

    def judge(self, items, **kw: Any) -> dict[str, Any]:
        self._record(items)
        raise AIUnavailable("spy: no AI")

    def interview_turn(self, state, **kw: Any) -> dict[str, Any]:
        self._record(state)
        raise AIUnavailable("spy: no AI")
