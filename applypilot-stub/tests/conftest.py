"""Fictional ProofCV and JobPulse data for the tests. No real person or company is described here.

Shapes follow contracts/schemas (tailor_output, honesty_report, job); test_contracts.py checks that.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

# Import the package from src/ even when the editable install's .pth file is skipped (macOS can
# mark it hidden, and Python 3.12+ ignores hidden .pth files).
_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

BASE_URL = "https://proofcv.test"
API = f"{BASE_URL}/api/v1"
JOBPULSE_URL = "https://jobpulse.test"
JOBPULSE_API = f"{JOBPULSE_URL}/api/v1"
MAIN_KEY = "pcv_test_main_key"
ANSWERS_KEY = "pcv_test_answers_key"
JOBPULSE_KEY = "jp_test_key"
JOB_ID = "jp_backend-engineer-demo"
PDF_BYTES = b"%PDF-1.7\n% fictional resume\n%%EOF\n"

FACTS = [
    {
        "id": "f_101",
        "type": "bullet",
        "text": (
            "Built a Python service that reconciled 12,000 daily payments for a lending startup."
        ),
        "organization": "Kitebird Finance",
        "title": "Backend Engineer",
        "start_date": "2022-07-01",
        "end_date": None,
        "metrics": [{"value": 12000, "unit": "payments/day"}],
        "skills": ["Python"],
        "status": "verified",
        "visibility": "resume",
    },
    {
        "id": "f_102",
        "type": "bullet",
        "text": "Cut report generation time from 40 minutes to 6 minutes by rewriting SQL queries.",
        "organization": "Kitebird Finance",
        "metrics": [{"value": 40, "unit": "minutes"}, {"value": 6, "unit": "minutes"}],
        "skills": ["SQL"],
        "status": "verified",
        "visibility": "resume",
    },
    {
        "id": "f_103",
        "type": "project",
        "text": "Helped build an open-source CLI that parses GST invoices.",
        "skills": ["Python"],
        "status": "verified",
        "visibility": "resume",
    },
    {
        "id": "f_104",
        "type": "skill",
        "text": "Python",
        "skills": ["Python"],
        "status": "verified",
        "visibility": "resume",
    },
]

HONESTY_PASSED = {
    "passed": True,
    "dropped_bullets": [],
    "code_checks": [],
    "judge": [],
    "checked_at": "2026-12-17T06:00:00Z",
}

HONESTY_FAILED = {
    "passed": False,
    "dropped_bullets": [
        {
            "bullet_index": 0,
            "text": "Led a team of 10 engineers on the payments service.",
            "fact_ids": ["f_101"],
            "reason": "number_not_in_facts: 10 is in no cited fact",
        }
    ],
    "code_checks": [
        {
            "bullet_index": 0,
            "rule": "number_not_in_facts",
            "detail": "10 does not appear in f_101.",
        }
    ],
    "judge": [],
    "checked_at": "2026-12-17T06:00:00Z",
}

RESUME = {
    "id": "rs_9001",
    "profile_version": 7,
    "job_ref": {"source": "jobpulse", "job_id": JOB_ID},
    "audience": "startup",
    "template": "experienced",
    "sections": [
        {
            "name": "Experience",
            "bullets": [
                {"text": "Built a Python payments reconciliation service.", "fact_ids": ["f_101"]},
                {"text": "Cut report time from 40 to 6 minutes with SQL.", "fact_ids": ["f_102"]},
            ],
        }
    ],
    "summary": {"text": "Backend engineer working in Python.", "fact_ids": ["f_101", "f_104"]},
    "honesty_report": HONESTY_PASSED,
    "keyword_coverage": {"covered": ["Python", "SQL"], "missing": ["Kubernetes", "Terraform"]},
    "gaps": [
        {"skill": "2+ years backend experience", "reason": "No verified fact states the years."},
        {"skill": "Kubernetes", "reason": "No verified fact mentions Kubernetes."},
        {"skill": "Terraform", "reason": "No verified fact mentions Terraform."},
    ],
    "page_count": 1,
    "created_at": "2026-12-17T06:00:00Z",
}

JOB = {
    "id": JOB_ID,
    "title": "Backend Engineer (Python)",
    "company": {"name": "Nimbus Ledger", "type": "startup", "city": "Pune"},
    "location": {"cities": ["Pune"], "remote": "hybrid"},
    "experience_years": {"min": 2, "max": 5},
    "description": "Fictional job ad used only in tests.",
    "must_have_skills": ["Python", "SQL"],
    "nice_to_have_skills": ["Terraform", "Kubernetes"],
    "posted_at": "2026-12-10T05:30:00Z",
    "status": "open",
    "source_url": "https://careers.nimbusledger.example/jobs/backend-engineer-demo",
}

ANSWERS = {
    "notice_period_days": 30,
    "current_ctc_lpa": 9.5,
    "expected_ctc_lpa": 13,
    "preferred_cities": ["Pune", "Bengaluru"],
    "relocation": True,
    "work_authorization": "Indian citizen",
}


@pytest.fixture
def facts():
    return copy.deepcopy(FACTS)


@pytest.fixture
def resume():
    return copy.deepcopy(RESUME)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("PROOFCV_BASE_URL", BASE_URL)
    monkeypatch.setenv("PROOFCV_API_KEY", MAIN_KEY)
    monkeypatch.delenv("PROOFCV_ANSWERS_KEY", raising=False)
    monkeypatch.delenv("JOBPULSE_BASE_URL", raising=False)
    monkeypatch.delenv("JOBPULSE_API_KEY", raising=False)
    monkeypatch.setenv("AI_PROVIDER", "none")
    return monkeypatch
