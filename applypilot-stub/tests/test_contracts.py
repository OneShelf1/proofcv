"""Test fixtures must match contracts/schemas, so the tests use shapes the backend sends."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import HONESTY_FAILED, HONESTY_PASSED, JOB, JOB_ID, RESUME
from jsonschema import Draft202012Validator

from applypilot.citations import resume_fact_ids
from applypilot.draft import JOB_ID_RE

SCHEMAS = Path(__file__).resolve().parents[2] / "contracts" / "schemas"

pytestmark = pytest.mark.skipif(
    not SCHEMAS.is_dir(), reason="contracts/schemas not found (stub used outside the repo)"
)


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("report", [HONESTY_PASSED, HONESTY_FAILED])
def test_honesty_reports_match_the_contract(report):
    _validator("honesty_report").validate(report)


def test_resume_tailoring_fields_match_the_contract():
    tailored = {
        "summary": RESUME["summary"],
        "sections": RESUME["sections"],
        "selected_fact_ids": resume_fact_ids(RESUME),
        "keyword_coverage": RESUME["keyword_coverage"],
        "gaps": RESUME["gaps"],
    }
    _validator("tailor_output").validate(tailored)


def test_job_matches_the_contract():
    _validator("job").validate(JOB)


def test_job_id_pattern_matches_the_contract():
    schema = json.loads((SCHEMAS / "job.schema.json").read_text(encoding="utf-8"))
    assert JOB_ID_RE.pattern == schema["properties"]["id"]["pattern"]
    assert JOB_ID_RE.match(JOB_ID)
