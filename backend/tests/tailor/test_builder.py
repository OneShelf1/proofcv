"""Unit tests of the pure helpers in app.tailor.builder."""

from __future__ import annotations

import pytest

from app.tailor.builder import (
    Line,
    assert_no_gaps,
    dedupe_roles,
    parent_of,
    role_kind,
    section_order,
    strip_project_prefix,
    trim_lines,
)
from app.tailor.errors import GapOnResume
from app.tailor.requirements import SkillIndex


def fact(**kw):
    base = {
        "id": kw.pop("id", "x"),
        "type": "bullet",
        "text": "t",
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": [],
        "status": "verified",
        "visibility": "resume",
    }
    base.update(kw)
    return base


@pytest.mark.parametrize(
    ("text", "title", "expected"),
    [
        (
            "spring-ledger-demo: toy ledger in Spring Boot",
            "spring-ledger-demo",
            "Toy ledger in Spring Boot",
        ),
        (
            "Payout Reconciliation Service - matches payout files",
            "Payout Reconciliation Service",
            "Matches payout files",
        ),
        (
            "Krishi Mitra (Aug 2024 - Oct 2024); Python",
            "Krishi Mitra",
            "Krishi Mitra (Aug 2024 - Oct 2024); Python",
        ),
        (
            "Built the parser for spring-ledger-demo",
            "spring-ledger-demo",
            "Built the parser for spring-ledger-demo",
        ),
        ("spring-ledger-demo:", "spring-ledger-demo", "spring-ledger-demo:"),  # nothing left
        ("no title here", None, "no title here"),
    ],
)
def test_strip_project_prefix(text, title, expected):
    assert strip_project_prefix(text, [fact(type="project", title=title, text=text)]) == expected


def test_strip_uses_the_project_fact_heading_not_a_bullet_title():
    project = fact(id="p", type="project", title="Ledger", text="Ledger: a ledger")
    bullet = fact(id="b", title="Other", text="Ledger: wrote tests")
    assert strip_project_prefix("Ledger: wrote tests", [bullet, project]) == "Wrote tests"


def test_role_kind():
    assert (
        role_kind(
            fact(type="role", title="Software Developer Intern", organization="Ambar Labs Pvt Ltd")
        )
        == "internship"
    )
    assert (
        role_kind(
            fact(type="role", title="Technical Head", organization="Bit Brigade - MVCE Coding Club")
        )
        == "position"
    )
    assert (
        role_kind(
            fact(
                type="role",
                title="Engineering Manager",
                organization="Halcyon Ridge Technology Centre",
            )
        )
        == "employment"
    )


def test_dedupe_roles_keeps_one_per_title_and_drops_untitled_tenure_lines():
    roles = [
        fact(
            id="a",
            type="role",
            title="Software Engineer",
            organization="Nilgiri Infotech",
            start_date="2022-07",
        ),
        fact(
            id="b",
            type="role",
            title="Software Engineer",
            organization="Nilgiri Infotech",
            start_date="2022-07",
            end_date="2023-09",
        ),
        fact(
            id="c", type="role", title=None, organization="Nilgiri Infotech", start_date="2021-07"
        ),
        fact(id="d", type="role", title="Associate Engineer", organization="Nilgiri Infotech"),
        fact(id="e", type="role", title=None, organization="Solo Org"),
    ]
    assert [r["id"] for r in dedupe_roles(roles)] == ["b", "d", "e"]


def test_parent_of_never_guesses():
    se = fact(
        id="se",
        type="role",
        title="Software Engineer",
        organization="Nilgiri",
        start_date="2022-07",
        end_date="2023-09",
    )
    ae = fact(
        id="ae",
        type="role",
        title="Associate Engineer",
        organization="Nilgiri",
        start_date="2021-07",
        end_date="2022-06",
    )
    reps = [se, ae]
    assert parent_of(fact(title="Software Engineer", organization="Nilgiri"), reps) is se
    assert parent_of(fact(organization="Nilgiri", start_date="2021-09"), reps) is ae
    assert parent_of(fact(organization="Nilgiri"), reps) is None  # two roles, no dates
    assert parent_of(fact(organization="Nilgiri", start_date="2020-01"), reps) is None
    assert parent_of(fact(), reps) is None


def test_section_order_conventions():
    assert section_order("fresher", "gcc")[:3] == ["Education", "Skills", "Projects"]
    assert section_order("experienced", "government")[:2] == ["Skills", "Experience"]
    assert section_order("gcc", "mnc").index("Certifications") < section_order("gcc", "mnc").index(
        "Education"
    )
    assert section_order("experienced", "startup")[0] == "Projects"


def test_assert_no_gaps_raises_on_a_gap_line():
    skills = SkillIndex.of(["Java"])
    sections = [{"name": "Skills", "bullets": [{"text": "Java, Kafka", "fact_ids": ["x"]}]}]
    with pytest.raises(GapOnResume):
        assert_no_gaps(None, sections, [{"skill": "Kafka", "reason": "r"}], skills)
    assert_no_gaps(None, sections, [{"skill": "Terraform", "reason": "r"}], skills)
    with pytest.raises(GapOnResume):
        assert_no_gaps(
            {"text": "Uses Terraform", "fact_ids": ["x"]},
            [],
            [{"skill": "Terraform", "reason": "r"}],
            skills,
        )


def test_trim_lines_keeps_anchors_and_the_first_line_of_each_entry():
    lines = [Line("role", ["r"], "Experience", "anchor", "role:r")]
    lines += [Line(f"b{i}", ["b", "r"], "Experience", "content", "role:r") for i in range(5)]
    lines += [Line("proj", ["p"], "Projects", "content", "project:p")]
    lines += [Line("proj-b", ["q", "p"], "Projects", "content", "project:p")]
    kept, dropped = trim_lines(lines)
    texts = [line.text for line in kept]
    assert texts == ["role", "b0", "b1", "b2", "proj"]
    assert dropped == 3


# --------------------------------------------------------------------------- skills line citations


def _skills_line_for(slug: str, job_id: str, audience: str = "gcc"):
    from datetime import date

    from app.honesty import verified_skills_of
    from app.tailor.builder import Profile, skills_lines
    from app.tailor.requirements import resolve_requirements
    from tests.tailor.helpers import fixture_facts, job_input

    facts = fixture_facts(slug, all_verified=True)
    profile = Profile.of(facts, date(2026, 12, 17))
    reqs = resolve_requirements(job_input(job_id), None)
    skills = SkillIndex.of(verified_skills_of(profile.by_id))
    return skills_lines(profile, reqs, skills, audience=audience, limit=1), profile


def test_skills_line_cites_a_fact_that_spells_out_each_name():
    """The job's spelling "Data Structures and Algorithms" is printed only with a fact that
    says so (fresher_ananya-f38 / f71 / ...), never on fresher_ananya-f60 ("Data Structures")
    alone."""
    from app.tailor.builder import _names
    from tests.tailor.helpers import split_skills

    lines, profile = _skills_line_for("fresher_ananya", "jp_altmark-graduate-engineer-trainee")
    assert lines
    for line in lines:
        cited = [profile.by_id[i] for i in line["fact_ids"]]
        for name in split_skills(line["text"]):
            backed = any(
                _names(w, name)
                for f in cited
                for w in [f["text"], f.get("title") or "", *f.get("skills", [])]
            )
            assert backed, (name, line["fact_ids"])


def test_unbacked_job_spelling_falls_back_to_the_candidates_wording():
    from app.tailor.builder import backing_facts

    profile = _profile_of(
        [
            {"id": "s1", "type": "skill", "text": "Data Structures", "skills": ["Data Structures"]},
        ]
    )
    assert backing_facts("Data Structures and Algorithms", ["s1"], profile) == []
    assert backing_facts("Data Structures", ["s1"], profile) == ["s1"]


def _profile_of(raw):
    from datetime import date

    from app.tailor.builder import Profile

    return Profile.of([fact(**r) for r in raw], date(2026, 12, 17))


# --------------------------------------------------------------------------- PDF etag (no db)


def test_pdf_etag_covers_cited_fact_rows():
    from app.tailor.service import cited_facts_digest, pdf_etag

    resume = {
        "summary": None,
        "sections": [{"name": "Experience", "bullets": [{"text": "t", "fact_ids": ["a", "b"]}]}],
    }
    rows = {"a": fact(id="a", text="one"), "b": fact(id="b", text="two"), "c": fact(id="c")}
    digest = cited_facts_digest(resume, rows)
    tag = pdf_etag("res_x", 1, "experienced", digest)
    # An uncited fact does not change the tag; a cited one does, and so does losing it.
    assert cited_facts_digest(resume, {**rows, "c": fact(id="c", text="new")}) == digest
    edited = cited_facts_digest(resume, {**rows, "b": fact(id="b", text="two (edited)")})
    assert pdf_etag("res_x", 1, "experienced", edited) != tag
    missing = cited_facts_digest(resume, {"a": rows["a"]})
    assert missing != digest
    assert pdf_etag("res_x", 2, "experienced", digest) != tag  # contact version still counts


def test_page_ceiling_is_stored_in_job_ref_but_not_returned():
    from app.tailor.service import _dump_job_ref, _job_ref, _load_job_ref, _stored_max_pages

    stored = _dump_job_ref(_job_ref({"source": "pasted", "text": "x" * 60}, 1))
    assert _stored_max_pages(stored) == 1
    assert "max_pages" not in _load_job_ref(stored)
    assert _stored_max_pages(None) is None and _stored_max_pages("jp_abc") is None
