"""AI_PROVIDER=none tailoring of the fixture candidates: original fact text only, nothing
invented, gaps never on the resume, rendered within the page limit and ATS-readable."""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.ai.none import NoneProvider
from app.render import PageLimitExceeded, extract_text
from app.tailor import builder
from app.tailor.builder import NONE_MODE_NOTE, tailor_core
from app.tailor.requirements import SkillIndex, is_held
from tests.tailor.helpers import (
    JOB_PAIRS,
    SLUGS,
    assert_gaps_not_on_resume,
    assert_no_invention,
    contact,
    fid,
    fixture_facts,
    job_input,
    pasted_job,
    usable,
    verified_skill_names,
)

TODAY = date(2026, 12, 17)
CASES = [
    (slug, job, aud) for slug in SLUGS for job, aud in zip(JOB_PAIRS[slug], ("s", "g"), strict=True)
]


def _run(facts, job, *, audience=None, max_pages=2, **kwargs):
    return tailor_core(
        facts,
        job,
        audience=audience or job.get("company_type") or "startup",
        max_pages=max_pages,
        provider=NoneProvider(),
        today=TODAY,
        **kwargs,
    )


@pytest.mark.parametrize(("slug", "job_id", "_kind"), CASES)
def test_none_mode_tailors_each_fixture_without_invention(slug, job_id, _kind):
    facts = fixture_facts(slug)
    job = job_input(job_id)
    result = _run(facts, job, contact=contact(slug))

    assert result.mode == "none"
    assert NONE_MODE_NOTE in result.notes
    assert result.summary is None
    assert_no_invention(result, facts, verbatim=True)
    assert_gaps_not_on_resume(result)

    report = result.honesty_report
    assert report["passed"] is True
    assert report["judge"] == []
    assert report["checked_at"].endswith("Z")

    # Gaps are exactly the must-haves no verified skill backs.
    skills = SkillIndex.of(verified_skill_names(usable(facts)))
    expected = [s for s in job["must_have_skills"] if not is_held(s, skills)]
    assert [g["skill"] for g in result.gaps] == expected

    coverage = result.keyword_coverage
    assert set(coverage) == {"covered", "missing", "score"}
    assert not set(coverage["covered"]) & set(coverage["missing"])
    for gap in result.gaps:
        assert gap["skill"] in coverage["missing"]

    assert result.page_count in (1, 2)
    assert result.pdf.startswith(b"%PDF")
    text, pages = extract_text(result.pdf)
    assert pages == result.page_count
    # The contact header is printed from ContactInfo; no unverified fact text is.
    assert contact(slug).email in text
    unverified = [f for f in facts if f["status"] != "verified"]
    cited = set(result.cited_fact_ids)
    assert not cited & {f["id"] for f in unverified}


@pytest.mark.parametrize("slug", SLUGS)
def test_conventions_by_audience_and_experience(slug):
    facts = fixture_facts(slug)
    startup_job, gcc_job = JOB_PAIRS[slug]
    startup = _run(facts, job_input(startup_job), audience="startup")
    gcc = _run(facts, job_input(gcc_job), audience="gcc")
    names = [s["name"] for s in startup.sections]
    assert names[0] == "Projects"  # startups lead with projects
    if slug == "fresher_ananya":
        assert startup.template == gcc.template == "fresher"
        assert startup.page_count == 1
        gcc_names = [s["name"] for s in gcc.sections]
        assert gcc_names[:2] == ["Education", "Skills"]
        assert "Internships" in gcc_names
    else:
        assert startup.template == "experienced"
        assert gcc.template == "gcc"
        assert [s["name"] for s in gcc.sections][:2] == ["Skills", "Experience"]


def test_gcc_uses_the_jobs_exact_skill_names_where_held():
    facts = fixture_facts("fresher_ananya")
    result = _run(facts, job_input("jp_nimbuspatra-sde1-fullstack"), audience="gcc")
    skills = " ".join(
        b["text"] for s in result.sections if s["name"] == "Skills" for b in s["bullets"]
    )
    assert "React" in skills.split(", ") or ", React," in skills or skills.startswith("React,")
    assert "React.js" not in skills  # the job says "React"; the verified skill is React.js
    startup = _run(facts, job_input("jp_nimbuspatra-sde1-fullstack"), audience="startup")
    startup_skills = [s for s in startup.sections if s["name"] == "Skills"][0]["bullets"]
    assert any("React.js" in b["text"] for b in startup_skills)  # no renaming for startups


def test_project_title_prefix_is_dropped():
    facts = fixture_facts("dev4y_rahul")
    result = _run(facts, job_input("jp_rupeeloom-backend-java"))
    projects = [b for s in result.sections if s["name"] == "Projects" for b in s["bullets"]]
    ledger = [b for b in projects if fid("dev4y_rahul", "f88") in b["fact_ids"]]
    assert ledger, projects
    assert ledger[0]["text"] == "Toy double-entry ledger in Spring Boot (weekend project)"
    text, _ = extract_text(result.pdf)
    assert "spring-ledger-demo: toy" not in text.replace("\n", " ")


@pytest.mark.parametrize(
    ("slug", "job_id"),
    [
        ("fresher_ananya", "jp_nimbuspatra-sde1-fullstack"),
        ("dev4y_rahul", "jp_nordhavn-senior-backend"),
        ("gcc_manager_meera", "jp_indravani-devops-engineer"),
    ],
)
def test_every_fact_verified_still_invents_nothing_and_fits(slug, job_id):
    """Duplicates from several sources are folded; the page limit still holds."""
    facts = fixture_facts(slug, all_verified=True)
    result = _run(facts, job_input(job_id), contact=contact(slug))
    assert_no_invention(result, facts, verbatim=True)
    assert_gaps_not_on_resume(result)
    texts = [b["text"].casefold() for s in result.sections for b in s["bullets"]]
    assert len(texts) == len(set(texts)), "a line is repeated"
    assert result.page_count <= (1 if slug == "fresher_ananya" else 2)


def test_hedged_skill_is_never_printed_bare():
    """Rahul's Kubernetes is 'familiar, not expert': it stays off the skills line."""
    facts = fixture_facts("dev4y_rahul", all_verified=True)
    result = _run(facts, job_input("jp_nordhavn-senior-backend"))
    skills = [b["text"] for s in result.sections if s["name"] == "Skills" for b in s["bullets"]]
    assert skills and not any("Kubernetes" in line for line in skills)
    assert any("Python (basic)" in line for line in skills)


def test_unverified_and_private_facts_are_never_used():
    facts = fixture_facts("dev4y_rahul")
    planted = [
        {
            "id": "planted-unverified",
            "type": "bullet",
            "text": "Ran production Kubernetes clusters for the payments team",
            "organization": "Rupeeline Technologies Pvt Ltd",
            "title": "Backend Engineer",
            "start_date": None,
            "end_date": None,
            "metrics": [],
            "skills": ["Kubernetes"],
            "status": "unverified",
            "visibility": "resume",
        },
        {
            "id": "planted-private",
            "type": "skill",
            "text": "Terraform",
            "organization": None,
            "title": None,
            "start_date": None,
            "end_date": None,
            "metrics": [],
            "skills": ["Terraform"],
            "status": "verified",
            "visibility": "private",
        },
    ]
    result = _run(facts + planted, job_input("jp_nordhavn-senior-backend"))
    dumped = json.dumps(result.sections)
    assert "planted-" not in dumped and "Terraform" not in dumped
    assert "Kubernetes" in [g["skill"] for g in result.gaps]
    assert_gaps_not_on_resume(result)


def test_a_verified_line_naming_a_gap_skill_is_dropped():
    """A gap is never on the resume, even inside a verified fact's own words."""
    facts = fixture_facts("dev4y_rahul")
    facts.append(
        {
            "id": "gap-bullet",
            "type": "bullet",
            "text": "Attended a two-day Terraform workshop",
            "organization": "Rupeeline Technologies Pvt Ltd",
            "title": "Backend Engineer",
            "start_date": "2024-01",
            "end_date": "2024-01",
            "metrics": [],
            "skills": [],
            "status": "verified",
            "visibility": "resume",
        }
    )
    job = pasted_job(
        "Backend engineer for a payments startup. Must have: Java, Spring Boot, Terraform and "
        "PostgreSQL. Good to have: Kafka."
    )
    result = _run(facts, job, audience="startup")
    assert "Terraform" in [g["skill"] for g in result.gaps]
    texts = [b["text"] for s in result.sections for b in s["bullets"]]
    assert "Attended a two-day Terraform workshop" not in texts
    dropped = [
        d for d in result.honesty_report["dropped_bullets"] if d["fact_ids"][:1] == ["gap-bullet"]
    ]
    assert dropped and dropped[0]["reason"].startswith("gap_on_resume: Terraform")
    assert_gaps_not_on_resume(result)


def test_pasted_description_works_in_none_mode():
    facts = fixture_facts("gcc_manager_meera")
    job = pasted_job(
        "Engineering Manager, Payments (GCC, Hyderabad). 10+ years. Must have: Java, "
        "Microservices, Kafka, people management. Good to have: Kubernetes, Terraform."
    )
    result = _run(facts, job, audience="gcc")
    assert_no_invention(result, facts, verbatim=True)
    assert "Kubernetes" in result.keyword_coverage["missing"]
    assert result.requirements.source == "code"
    assert_gaps_not_on_resume(result)


def test_nothing_verified_fails_honesty():
    facts = [dict(f, status="unverified") for f in fixture_facts("dev4y_rahul")]
    with pytest.raises(builder.HonestyFailed) as failed:
        _run(facts, job_input("jp_rupeeloom-backend-java"))
    assert failed.value.report["passed"] is False


def test_one_page_request_is_honoured_for_experienced():
    facts = fixture_facts("gcc_manager_meera", all_verified=True)
    result = _run(facts, job_input("jp_veridian-engineering-manager"), max_pages=1)
    assert result.page_count == 1


def test_page_limit_retry_trims_once(monkeypatch):
    calls = []
    real = builder.render_resume_pdf

    def fake_render(resume, *args, **kwargs):
        calls.append(sum(len(s["bullets"]) for s in resume["sections"]))
        if len(calls) == 1:
            raise PageLimitExceeded(page_count=2, limit=1)
        return real(resume, *args, **kwargs)

    monkeypatch.setattr(builder, "render_resume_pdf", fake_render)
    result = _run(fixture_facts("dev4y_rahul"), job_input("jp_rupeeloom-backend-java"))
    assert len(calls) == 2 and calls[1] < calls[0]
    assert any(note.startswith("trimmed ") for note in result.notes)


def test_page_limit_still_exceeded_raises(monkeypatch):
    def always_too_long(*_args, **_kwargs):
        raise PageLimitExceeded(page_count=3, limit=2)

    monkeypatch.setattr(builder, "render_resume_pdf", always_too_long)
    with pytest.raises(PageLimitExceeded):
        _run(fixture_facts("dev4y_rahul"), job_input("jp_rupeeloom-backend-java"))
