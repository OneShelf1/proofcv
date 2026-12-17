"""The client's calls must match the repo's openapi.yaml (paths, list envelope, error fields).

openapi.yaml is read as text (no YAML dependency): top-level path keys and a few schema names.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from applypilot import client as c

SPEC = Path(__file__).resolve().parents[2] / "openapi.yaml"

pytestmark = pytest.mark.skipif(not SPEC.is_file(), reason="openapi.yaml not found")


def _spec() -> str:
    return SPEC.read_text(encoding="utf-8")


def test_every_called_path_is_documented():
    paths = set(re.findall(r"^  (/[^:\s]+):\s*$", _spec(), re.MULTILINE))
    called = {"/meta", "/profile", "/facts", "/resumes", "/answers", "/suggestions"}
    called |= {c.resume_path("res_x").replace("res_x", "{id}")}
    called |= {c.resume_path("res_x", "/pdf").replace("res_x", "{id}")}
    assert called <= paths, called - paths
    assert c.API_PREFIX in _spec()


def test_fact_list_envelope_is_data():
    fact_list = _spec().split("\n    FactList:", 1)[1][:800]
    assert re.search(r"required: \[[^\]]*\bdata\b", fact_list), fact_list


def test_error_body_fields_the_client_reads():
    spec = _spec()
    for name in ("honesty_report", "insufficient_scope", "job_closed", "job_expired"):
        assert name in spec, name
    assert c.error_code({"error": "job_closed"}) == "job_closed"
    assert c.extract_honesty_report({"error": "honesty_check_failed", "honesty_report": {}}) == {}
