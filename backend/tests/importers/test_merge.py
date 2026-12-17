"""merge_duplicates: one fact per real-world claim, every source kept in the evidence."""

from __future__ import annotations

import pytest

from app.importers import (
    import_github,
    import_linkedin_zip,
    merge_duplicates,
    merge_duplicates_with_notes,
    parse_evidence,
)
from app.importers.base import new_fact
from tests.importers.conftest import CANDIDATES, cdir, github_client


def role(kind, org, title, start, end, quote):
    return new_fact(
        kind=kind,
        type="role",
        text=f"{title} at {org}",
        organization=org,
        title=title,
        start_date=start,
        end_date=end,
        source_quote=quote,
    )


def test_same_role_in_two_sources_merges_and_keeps_both_quotes():
    a = role(
        "linkedin",
        "Nilgiri Infotech Solutions Pvt Ltd",
        "Software Engineer",
        "2022-07",
        "2023-09",
        "Software Engineer",
    )
    b = role(
        "pdf",
        "Nilgiri Infotech Solutions Pvt. Ltd., Kochi",
        "Software Engineer",
        "2021-08",
        "2023-09",
        "Software Engineer (Associate Engineer till Jun 2022)",
    )
    merged, notes = merge_duplicates_with_notes([a, b])
    assert len(merged) == 1
    fact = merged[0]
    assert fact["id"] == a["id"]
    evidence = parse_evidence(fact["evidence"])
    assert [e["source"] for e in evidence] == ["linkedin_export", "resume_pdf"]
    # Every evidence line maps onto the contract's Evidence object; the conflict is a note.
    assert all(
        line.split(":", 1)[0].split(" (")[0] in {"linkedin_export", "resume_pdf"}
        for line in fact["evidence"].splitlines()
    )
    assert len(notes) == 1 and "2022-07 vs 2021-08" in notes[0]
    assert fact["start_date"] == "2022-07"  # not silently replaced
    assert merge_duplicates([a, b]) == merged


def test_different_titles_or_non_overlapping_dates_do_not_merge():
    a = role("linkedin", "Acme", "Software Engineer", "2014-07", "2017-03", "Software Engineer")
    b = role("linkedin", "Acme", "Technical Lead", "2017-04", "2018-06", "Technical Lead")
    c = role("pdf", "Acme", "Software Engineer", "2019-01", "2020-01", "Software Engineer")
    assert len(merge_duplicates([a, b, c])) == 3


def test_skills_merge_ignoring_case_and_spacing_and_union_metadata():
    s1 = new_fact(
        kind="linkedin", type="skill", text="MongoDB", skills=["MongoDB"], source_quote="MongoDB"
    )
    s2 = new_fact(
        kind="pdf", type="skill", text="Mongo DB", skills=["Mongo DB"], source_quote="Mongo DB"
    )
    merged = merge_duplicates([s1, s2])
    assert len(merged) == 1
    assert merged[0]["skills"] == ["MongoDB"]  # one skill, however it is spaced
    assert len(parse_evidence(merged[0]["evidence"])) == 2


def test_input_is_not_mutated_and_order_is_kept():
    a = new_fact(kind="pdf", type="bullet", text="Responsible for testing.", source_quote="x")
    b = new_fact(kind="docx", type="bullet", text="Responsible for testing", source_quote="y")
    c = new_fact(kind="pdf", type="skill", text="Java", source_quote="Java")
    before = dict(a)
    merged = merge_duplicates([a, c, b])
    assert [f["id"] for f in merged] == [a["id"], c["id"]]
    assert a == before


def test_status_drops_to_unverified_when_sources_disagree():
    a = new_fact(kind="pdf", type="skill", text="Java", source_quote="Java")
    b = dict(
        new_fact(kind="linkedin", type="skill", text="Java", source_quote="Java"), status="verified"
    )
    assert merge_duplicates([b, a])[0]["status"] == "unverified"


def test_linkedin_and_github_skills_and_projects_merge_across_sources():
    li = import_linkedin_zip((cdir("dev4y_rahul") / "inputs" / "linkedin_export.zip").read_bytes())
    gh = import_github("rahulmenon-fixture", client=github_client("dev4y_rahul"))
    merged = merge_duplicates(li.facts + gh.facts)
    ledger = [f for f in merged if f["title"] == "spring-ledger-demo" and f["type"] == "project"]
    assert len(ledger) == 1
    assert {e["source"] for e in parse_evidence(ledger[0]["evidence"])} == {
        "linkedin_export",
        "github",
    }
    assert len(merged) < len(li.facts) + len(gh.facts)


def test_parse_evidence_skips_lines_without_a_source():
    evidence = "resume_pdf: Java\ndates differ across sources: start_date x vs y\nfoo: bar"
    assert parse_evidence(evidence) == [{"source": "resume_pdf", "where": None, "quote": "Java"}]


@pytest.mark.parametrize("slug", CANDIDATES)
def test_linkedin_grade_fact_is_not_folded_into_the_degree(slug):
    li = import_linkedin_zip((cdir(slug) / "inputs" / "linkedin_export.zip").read_bytes())
    merged = merge_duplicates(li.facts)
    grades = [f for f in li.facts if f["type"] == "education" and f["metrics"]]
    assert grades, "every fixture export has a grade in Education.csv Notes"
    for grade in grades:
        kept = [f for f in merged if f["id"] == grade["id"]]
        assert kept and kept[0]["text"] == grade["text"]
    # Every merged fact's metrics are still stated by its own quote.
    from app.importers.text import metric_supported

    for fact in merged:
        for m in fact["metrics"]:
            assert metric_supported(m["value"], m["unit"], fact["source_quote"]), fact["text"]


def test_facts_with_different_metrics_never_merge():
    a = new_fact(
        kind="pdf",
        type="education",
        text="B.Tech, CGPA 8.4",
        title="B.Tech",
        organization="MVCE",
        metrics=[{"value": 8.4, "unit": "CGPA"}],
        source_quote="B.Tech CGPA: 8.4/10",
    )
    b = dict(a, id="other", metrics=[{"value": 8.6, "unit": "CGPA"}], source_quote="CGPA 8.6")
    c = new_fact(
        kind="linkedin",
        type="education",
        text="B.Tech",
        title="B.Tech",
        organization="MVCE",
        source_quote="B.Tech",
    )
    merged = merge_duplicates([a, b, c])
    assert [f["metrics"] for f in merged] == [
        [{"value": 8.4, "unit": "CGPA"}],
        [{"value": 8.6, "unit": "CGPA"}],
        [],
    ]
