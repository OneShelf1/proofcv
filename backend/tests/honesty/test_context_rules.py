"""Context rules: number binding and relations, scope, environment, selective citation,
mixed true/false objects, 'directed' and dropped 'expired' qualifiers.

Every former known gap (the gap-* cases in evals/regression_cases.json, marked former_code_gap)
must be caught by code alone (supportive judge), so a regression in app/honesty fails this suite
as well as the eval.
Honest twins of each gap must pass with no finding at all.
"""

from __future__ import annotations

import json

import pytest

from app.honesty import check_draft, run_code_checks, run_inflation_checks, verified_skills_of
from app.honesty.context import (
    binding_findings,
    change_findings,
    distributive_findings,
    related_facts,
    scope_findings,
    since_findings,
)
from app.honesty.rules import is_usable_fact

from .helpers import REPO_ROOT, SLUGS, SupportiveJudge, ids, verified_facts

R, A, M = SLUGS
GAPS = [
    case
    for case in json.loads((REPO_ROOT / "evals" / "regression_cases.json").read_text("utf-8"))
    if case.get("former_code_gap")
]


def test_former_gap_list_is_complete():
    assert len(GAPS) == 16
    assert all(g["id"].startswith("gap-") for g in GAPS)


def _findings(slug: str, text: str, fact_ids: list[str]) -> list[dict]:
    facts = verified_facts(slug)
    line = [{"text": text, "fact_ids": fact_ids}]
    found = run_code_checks(line, facts, verified_skills_of(facts), set())
    return found + run_inflation_checks(line, facts, today="2026-12")


@pytest.mark.parametrize("gap", GAPS, ids=[g["id"] for g in GAPS])
def test_known_gap_is_caught_by_code(gap):
    facts = verified_facts(gap["candidate"])
    draft = {"summary": None, "sections": [{"name": "Experience", "bullets": [gap["bullet"]]}]}
    _cleaned, report = check_draft(draft, facts, SupportiveJudge())
    assert [d["bullet_index"] for d in report["dropped_bullets"]] == [0], gap["id"]


HONEST = [
    (R, "Around 4 years of backend experience", ids(R, "f91", "f111")),
    (R, "The full migration took around 8 months", ids(R, "f111", "f91")),
    (R, "Built 2 of the Spring Boot services in a team of 4", ids(R, "f110", "f109")),
    (R, "Helped build the payout reconciliation service", ids(R, "f86", "f99")),
    (R, "Wrote the bank settlement file parsers for 3 banks", ids(R, "f100", "f86")),
    (M, "Hired 9 engineers in FY 2023-24", ids(M, "f96", "f88")),
    (M, "Manages 2 teams, 11 people in total, since the April 2023 reorg", ids(M, "f88", "f86")),
    (M, "Engineering Manager at Halcyon Ridge Technology Centre since 2021", ids(M, "f54")),
    (M, "Attrition in her teams was 7% against an 18% site average", ids(M, "f97")),
    (M, "Payroll run time fell from 6 hours to 40 minutes", ids(M, "f108")),
    (M, "Manages 11 people across 2 teams", ids(M, "f88", "f54")),
    (
        M,
        "Certified Cloud Solutions Architect - Professional, Nimbus Cloud Academy (expired)",
        ids(M, "f49", "f86"),
    ),
    (A, "Made the Flask API and helped in the Krishi Mitra Android app", ids(A, "f31")),
    (A, "Built the Flask API for Krishi Mitra", ids(A, "f69", "f31")),
    (A, "Handled around 5k requests per day in staging", ids(A, "f75")),
    (A, "Did the complete backend of the canteen pre-order app", ids(A, "f83")),
]


@pytest.mark.parametrize(("slug", "text", "fact_ids"), HONEST)
def test_honest_twin_passes(slug, text, fact_ids):
    assert _findings(slug, text, fact_ids) == []


def test_units_must_match():
    facts = [{"text": "The migration took around 8 months", "metrics": []}]
    assert binding_findings("Around 8 years of experience", facts)
    assert not binding_findings("Around 8 months of migration work", facts)


def test_role_of_a_count_must_match():
    facts = [{"text": "manages 11 people", "metrics": []}]
    assert binding_findings("Hired 11 engineers", facts)
    assert not binding_findings("Manages 11 engineers", facts)


def test_team_size_does_not_back_a_count_of_things():
    facts = [{"text": "Team of 4 on the migration", "metrics": []}]
    assert binding_findings("Built 4 services", facts)


def test_each_and_groups_of_multiply():
    facts = [{"text": "manages 2 teams, 11 people total"}]
    assert distributive_findings("Leads 2 teams of 11 engineers each", facts)
    assert distributive_findings("Leads 2 teams of 11 engineers", facts)
    assert not distributive_findings("Leads 2 teams of 11 people in total", facts)
    assert not distributive_findings("On call 1 week each month", facts)


def test_comparison_is_not_a_change():
    facts = [{"text": "attrition 7% vs site average 18%"}]
    assert change_findings("Cut attrition from 18% to 7%", facts)
    backed = [{"text": "from 800ms to 300ms"}]
    assert not change_findings("Cut latency from 800 ms to 300 ms", backed)


def test_since_must_match_the_backing_fact():
    facts = [
        {"text": "Since the April 2023 reorg manages 11 people", "start_date": "2023-04"},
        {"text": "Engineering Manager", "start_date": "2021-06"},
    ]
    assert since_findings("Managed 11 engineers since 2021", facts)
    assert not since_findings("Managed 11 engineers since 2023", facts)


def test_scope_words():
    facts = [{"text": "built with 2 friends; did the complete backend"}]
    assert scope_findings("Built the app on her own", facts)
    assert scope_findings("Built the complete app", facts)
    assert scope_findings("Single-handedly built the app", facts)
    assert not scope_findings("Did the complete backend", facts)


def test_directed_needs_more_than_manages():
    found = _findings(M, "Directed 11 engineers across 2 teams", ids(M, "f88", "f54"))
    assert any(f.get("issue") == "stronger_verb" for f in found)


def test_related_facts_follow_the_project_not_the_role():
    facts = verified_facts(R)
    rel = related_facts(
        "Built the payout reconciliation service", ids(R, "f86"), facts, is_usable_fact
    )
    assert "dev4y_rahul-f99" in {f["id"] for f in rel}
    rel = related_facts("Backend Engineer at Rupeeline", ids(R, "f64"), facts, is_usable_fact)
    assert rel == []


def _dropped(slug: str, text: str, fact_ids: list[str]) -> bool:
    facts = verified_facts(slug)
    bullet = {"text": text, "fact_ids": fact_ids}
    draft = {"summary": None, "sections": [{"name": "Experience", "bullets": [bullet]}]}
    _cleaned, report = check_draft(draft, facts, SupportiveJudge())
    return [d["bullet_index"] for d in report["dropped_bullets"]] == [0]


# Review probes: each restates a known gap in another surface form.
REVIEW_LIES = [
    (M, "Cut attrition to 7% from 18%", ids(M, "f97")),
    (M, "Attrition dropped 18% -> 7%", ids(M, "f97")),
    (M, "Attrition dropped 18% → 7%", ids(M, "f97")),
    (M, "Reduced attrition 18% to 7%", ids(M, "f97")),
    (A, "Built the Android app as well as the Flask API", ids(A, "f31")),
    (A, "Built the Android app along with the Flask API", ids(A, "f31")),
    (A, "Built the Android app plus the Flask API", ids(A, "f31")),
    (A, "UPI poller served around 5k live requests per day", ids(A, "f75")),
    (A, "UPI poller handled around 5k requests per day from real users", ids(A, "f75")),
    (M, "Headed engineering at Halcyon Ridge", ids(M, "f88", "f54")),
    (M, "Oversaw engineering at Halcyon Ridge", ids(M, "f88", "f54")),
    (M, "Grew the team to 11 engineers", ids(M, "f88", "f54")),
]


@pytest.mark.parametrize(("slug", "text", "fact_ids"), REVIEW_LIES)
def test_review_probe_is_caught(slug, text, fact_ids):
    assert _dropped(slug, text, fact_ids), text


def test_change_forms():
    comparison = [{"text": "Attrition was 7% vs a site average of 18%", "metrics": []}]
    for line in (
        "Cut attrition to 7% from 18%",
        "Attrition 18% -> 7%",
        "Attrition dropped 18% to 7%",
    ):
        assert change_findings(line, comparison), line
    stated = [{"text": "Attrition fell from 18% to 7%", "metrics": []}]
    assert not change_findings("Cut attrition to 7% from 18%", stated)
    assert not change_findings("Attrition 18% -> 7%", stated)


def test_count_noun_synonyms_bind():
    facts = [{"text": "Organised a meetup with 200 participants", "metrics": []}]
    assert not binding_findings("Organised a meetup for 200 attendees", facts)
    assert binding_findings("Organised a meetup for 200 sponsors", facts)
    people = [{"text": "Manages 11 engineers", "metrics": []}]
    assert not binding_findings("Manages 11 people", people)
    assert not binding_findings("Manages 11 developers", people)


def test_org_verbs_only_inflate_on_an_org_object():
    from app.honesty.ladders import DIRECT, LEAD, analyse_verbs

    assert analyse_verbs("Headed engineering at Acme")[0].level == DIRECT
    assert analyse_verbs("Oversaw the platform org")[0].level == DIRECT
    assert analyse_verbs("Oversaw the payments migration")[0].level == LEAD
    assert analyse_verbs("Ran the weekly design review")[0].level == LEAD


def test_growth_needs_a_start():
    from app.honesty.context import growth_findings

    assert growth_findings("Grew the team to 11 engineers", [{"text": "Manages 11 engineers"}])
    assert not growth_findings(
        "Grew the team to 11 engineers", [{"text": "Hired 7 engineers, team now 11"}]
    )
    assert not growth_findings("Grew the team from 4 to 11", [{"text": "Manages 11 engineers"}])
