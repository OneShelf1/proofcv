"""Job requirements by code, held skills, gaps and keyword coverage."""

from __future__ import annotations

import hashlib

import pytest

from app.ai.none import NoneProvider
from app.tailor.requirements import (
    Requirements,
    SkillIndex,
    compute_gaps,
    extract_requirements,
    is_held,
    job_spelling,
    keyword_coverage,
    mentions_gap,
    normalise_job_text,
    resolve_requirements,
)
from app.tailor.service import _job_ref
from tests.tailor.helpers import FakeProvider, job_input

PASTED = """Senior Software Engineer, Payments Platform (GCC, Hyderabad). 4-7 years. Must have:
Java or Go, PostgreSQL, REST APIs, AWS. Good to have: Kafka, Kubernetes. Hybrid, 3 days
in office."""


def test_extract_requirements_splits_must_and_nice():
    reqs = extract_requirements(PASTED, title="")
    assert reqs.must_have == ["Java", "Go", "PostgreSQL", "REST APIs", "AWS"]
    assert reqs.nice_to_have == ["Kafka", "Kubernetes"]
    assert reqs.seniority == "senior"
    assert reqs.audience_hint == "gcc"
    assert reqs.source == "code"


def test_good_to_have_heading_applies_to_the_lines_below():
    text = (
        "We are hiring a backend developer.\nWhat we are looking for:\n- Strong Python\n"
        "- SQL\nGood to have:\n- Docker\n- Experience with AWS\n"
    )
    reqs = extract_requirements(text)
    assert reqs.must_have == ["Python", "SQL"]
    assert reqs.nice_to_have == ["Docker", "AWS"]


def test_jobpulse_lists_are_authoritative_without_ai():
    job = job_input("jp_nordhavn-senior-backend")
    reqs = resolve_requirements(job, NoneProvider())
    assert reqs.must_have == ["Java", "Spring Boot", "Kafka", "Kubernetes", "PostgreSQL"]
    assert "Terraform" in reqs.nice_to_have
    assert reqs.audience_hint == "gcc"


def test_ai_requirements_are_merged_with_the_jobpulse_lists():
    job = job_input("jp_rupeeloom-backend-java")
    provider = FakeProvider(
        requirements={
            "must_have": ["Java", "2+ years backend experience"],
            "nice_to_have": ["Kafka", "Grafana"],
            "seniority": "mid",
            "audience_hint": "startup",
        }
    )
    reqs = resolve_requirements(job, provider)
    assert reqs.source == "ai"
    assert reqs.must_have[:5] == job["must_have_skills"]
    assert "2+ years backend experience" in reqs.must_have
    assert reqs.must_have.count("Java") == 1
    assert "Grafana" in reqs.nice_to_have and reqs.nice_to_have.count("Kafka") == 1


def test_ai_unavailable_falls_back_to_code():
    job = {"source": "pasted", "text": PASTED, "title": None}
    reqs = resolve_requirements(job, FakeProvider(requirements=None))
    assert reqs.source == "code"
    assert "PostgreSQL" in reqs.must_have


SKILLS = SkillIndex.of(["Spring Boot", "MySQL", "Agile", "UPI", "People Management", "React.js"])


@pytest.mark.parametrize(
    ("requirement", "held"),
    [
        ("Java", True),  # a verified Spring Boot backs Java
        ("SQL", True),  # MySQL backs SQL
        ("Spring Boot", True),
        ("Agile/Scrum", True),  # either is enough
        ("Kafka", False),
        ("Java and Kafka", False),
        ("UPI/NPCI integration", True),
        ("People Management", True),
        ("Stakeholder Management", False),
        ("AWS Certified Solutions Architect", False),
        ("React", True),
        ("2+ years backend experience", False),
    ],
)
def test_is_held(requirement, held):
    assert is_held(requirement, SKILLS) is held


def test_gaps_are_only_unheld_must_haves():
    reqs = Requirements(must_have=["Java", "Kafka", "Stakeholder Management"], nice_to_have=["Go"])
    gaps = compute_gaps(reqs, SKILLS)
    assert [g["skill"] for g in gaps] == ["Kafka", "Stakeholder Management"]
    assert gaps[0]["reason"] == "No verified fact mentions Kafka."


@pytest.mark.parametrize(
    ("text", "gap", "hit"),
    [
        ("Moved notifications to Kafka", "Kafka", True),
        ("Moved notifications to apache kafka", "Kafka", True),
        ("Built Spring Boot services", "Kafka", False),
        ("Handled stakeholder management for the bank", "Stakeholder Management", True),
        ("Managed stakeholders", "Stakeholder Management", False),
        ("Built Spring Boot services", "Java and Kafka", False),  # Java is held
        ("Wrote a Kafka consumer", "Java and Kafka", True),
    ],
)
def test_mentions_gap(text, gap, hit):
    assert mentions_gap(text, gap, SKILLS) is hit


def test_keyword_coverage_counts_only_held_requirements_on_the_resume():
    reqs = Requirements(must_have=["Java", "SQL", "Kafka"], nice_to_have=["Agile/Scrum"])
    coverage = keyword_coverage(reqs, SKILLS, ["Spring Boot, MySQL", "Built a service"])
    assert coverage["covered"] == ["Java", "SQL"]
    assert coverage["missing"] == ["Kafka"]
    assert coverage["score"] == 0.5


def test_job_spelling_never_drops_a_qualifier():
    reqs = Requirements(must_have=["React", "Python"], nice_to_have=[])
    assert job_spelling("React.js", reqs) == "React"
    assert job_spelling("Python (basic)", reqs) == "Python (basic)"
    assert job_spelling("MySQL", reqs) == "MySQL"


def test_pasted_job_ref_hash_ignores_whitespace_noise():
    a = normalise_job_text("Backend engineer.\r\n\r\n\r\n  Java,   Spring Boot  \n")
    b = normalise_job_text("Backend engineer.\n\nJava, Spring Boot")
    assert a == b
    ref = _job_ref({"source": "pasted", "text": a})
    assert ref == {
        "source": "pasted",
        "job_id": None,
        "title": None,
        "company_name": None,
        "description_sha256": hashlib.sha256(b.encode()).hexdigest(),
    }
