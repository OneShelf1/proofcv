"""Regression tests for the review probes: every way past the code rules that was found.

Each planted lie is also generated in variants (extra role-fact citations, lower case, title
case, synonym verbs, other number spellings), so the code rules are tested on the kind of lie,
not on one hand-picked string. The judge is never involved here.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.honesty import (
    check_draft,
    claimed_titles,
    extract_claims,
    extract_numbers,
    run_code_checks,
    run_inflation_checks,
    verified_skills_of,
)

from .helpers import SLUGS, SupportiveJudge, draft, ids, verified_facts
from .test_planted_lies import HONEST, LIES

R, A, M = SLUGS


def fact(fid: str, text: str, **kw: Any) -> dict[str, Any]:
    base = {
        "id": fid,
        "type": "bullet",
        "text": text,
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": [],
        "status": "verified",
        "visibility": "resume",
        "evidence": None,
    }
    base.update(kw)
    return base


def findings(text: str, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {f["id"]: f for f in facts}
    line = [{"text": text, "fact_ids": list(by_id)}]
    return run_code_checks(line, by_id, verified_skills_of(by_id), set()) + run_inflation_checks(
        line, by_id, today="2026-12"
    )


def fixture_findings(slug: str, text: str, fact_ids: list[str]) -> list[dict[str, Any]]:
    facts = verified_facts(slug)
    line = [{"text": text, "fact_ids": fact_ids}]
    return run_code_checks(line, facts, verified_skills_of(facts), set()) + run_inflation_checks(
        line, facts
    )


def kinds(found: list[dict[str, Any]]) -> set[str]:
    return {f.get("rule") or f.get("issue") for f in found}


# The candidates' own role facts (with start/end months). A tailor cites these next to a bullet
# fact all the time; they must never lend a lie their numbers, verbs or titles.
ROLE_FACTS = {
    R: ids(R, "f37", "f108", "f01"),
    A: ids(A, "f22", "f46", "f50"),
    M: ids(M, "f25", "f31", "f37"),
}


# ---------------------------------------------------------------- blocker: date months


@pytest.mark.parametrize(
    ("text", "fact_ids"),
    [
        # f37 starts 2023-10: its month must not back "10".
        ("Part of a team of 10 on the microservices migration", ids(R, "f109", "f37")),
        # f108 ends 2023-09: its month must not back "9".
        ("Part of a team of 9 on the microservices migration", ids(R, "f109", "f108")),
        # f43 runs 2021-08 to 2022-06: neither month backs "8" or "6".
        ("Part of a team of 8 on the microservices migration", ids(R, "f109", "f43")),
        ("Part of a team of 6 on the microservices migration", ids(R, "f109", "f43")),
    ],
)
def test_role_date_month_never_backs_a_count(text, fact_ids):
    found = fixture_findings(R, text, fact_ids)
    assert "number_not_in_facts" in kinds(found)
    cleaned, report = check_draft(
        draft([{"text": text, "fact_ids": fact_ids}]), verified_facts(R), SupportiveJudge()
    )
    assert report["passed"] is False


def test_month_does_not_back_ten_years():
    role = fact("r1", "Software Engineer at Acme", type="role", start_date="2015-10")
    team = fact("b1", "Team of 4 on the Java billing service")
    assert "number_not_in_facts" in kinds(
        findings("ten years of Java on the billing service", [team, role])
    )
    # The year of a date still backs a year.
    assert findings("Software Engineer at Acme since 2015", [role]) == []


# ---------------------------------------------------------------- verb ladder fails closed

HELPED = fact("h1", "Helped build the claims dashboard with a team of 4")
STRONG_VERBS = re.findall(
    r"\S+",
    "Orchestrated Launched Initiated Revamped Transformed Scaled Redesigned Conceptualised "
    "Conceptualized Masterminded Authored Mentored Spearheaded Owned Delivered Engineered "
    "Shipped Drove Grew Overhauled Modernised Streamlined Pioneered Established Envisioned "
    "Reimagined Rearchitected Turbocharged Orchestrates Mentors Spearheading",
)


@pytest.mark.parametrize("verb", STRONG_VERBS)
@pytest.mark.parametrize("case", [str, str.lower])
def test_strong_verb_sweep_against_helped_fact(verb, case):
    text = case(f"{verb} the claims dashboard with a team of 4")
    assert "stronger_verb" in kinds(findings(text, [HELPED]))


def test_helped_fact_honest_controls_pass():
    assert findings("Helped build the claims dashboard with a team of 4", [HELPED]) == []
    assert findings("helped build the claims dashboard in a team of 4", [HELPED]) == []


def test_unknown_verb_passes_only_when_the_fact_uses_it_for_the_candidate():
    reduced = fact("r1", "Reduced latency of the claims service")
    helped = fact("r2", "Helped reduce latency of the claims service")
    assert findings("Reduced latency of the claims service", [reduced]) == []
    assert "stronger_verb" in kinds(findings("Reduced latency of the claims service", [helped]))
    improve = fact("r3", "Helped improve performance of the claims service")
    assert "stronger_verb" in kinds(
        findings("Improved performance of the claims service", [improve])
    )


# ---------------------------------------------------------------- names, links, titles


@pytest.mark.parametrize(
    "text",
    [
        "Built the payment status API for razorpay and zomato",
        "Built the payment status API used by flipkart",
        "Built the payment status API at deccan paytech pvt ltd",
        "Built the payment status API for godavari cloud systems",
        "Built the payment status API for tech mahindra",
    ],
)
def test_lowercase_employer_names_are_flagged(text):
    f = fact("f1", "Built the payment status API at Rupeeline")
    assert "name_not_in_facts" in kinds(findings(text, [f]))


def test_lowercase_cited_employer_passes():
    f = fact("f1", "Built the payment status API at Rupeeline Technologies Pvt Ltd")
    assert findings("built the payment status api at rupeeline technologies pvt ltd", [f]) == []


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("Built the claims dashboard at claims.example.com", "claims.example.com"),
        ("Built the claims dashboard, see https://claims.example.com/demo", "example.com"),
        ("Built the claims dashboard; contact rahul.fake@example.com", "rahul.fake"),
        ("Built the claims dashboard, call +91 98765 43210", "98765"),
        ("Built the claims dashboard (github.com/rahul-fake/claims)", "rahul-fake"),
    ],
)
def test_contact_data_and_links_flagged_without_echoing_value(text, secret):
    f = fact("f1", "Built the claims dashboard")
    found = findings(text, [f])
    assert "name_not_in_facts" in kinds(found)
    assert all(secret not in x["detail"] for x in found)


def test_tech_names_with_dots_are_not_domains():
    f = fact("f1", "Built the dashboard in Node.js with Socket.io on ASP.NET during B.Tech")
    assert (
        findings("Built the dashboard in Node.js with Socket.io on ASP.NET during B.Tech", [f])
        == []
    )


@pytest.mark.parametrize(
    "text",
    [
        "Worked as tech lead on the payment status API",
        "Worked as team leader on the payment status API",
        "Team lead for Java microservices on the payment status API",
        "team lead for Java microservices on the payment status API",
        "promoted to engineering manager for the payment status API",
        "Senior engineer on the payment status API",
    ],
)
def test_lowercase_title_claims_are_flagged(text):
    f = fact(
        "f1",
        "Worked on the payment status API in Java microservices",
        title="Backend Engineer",
        organization="Rupeeline",
    )
    assert "name_not_in_facts" in kinds(findings(text, [f]))


def test_lowercase_title_matching_the_fact_passes():
    f = fact("f1", "Worked on the payment status API", title="Technical Lead")
    assert findings("Worked as tech lead on the payment status API", [f]) == []
    assert claimed_titles("served as team leader on X") == ["team leader"]
    assert claimed_titles("Reports to the director of engineering") == []


# ---------------------------------------------------------------- achievements

FINALIST = fact("a1", "Finalist at Smart India Hackathon 2023", type="award")


@pytest.mark.parametrize(
    "text",
    [
        "Ranked first at Smart India Hackathon 2023",
        "Topped Smart India Hackathon 2023",
        "Secured rank 1 at Smart India Hackathon 2023",
        "Came 1st at Smart India Hackathon 2023",
        "First place at Smart India Hackathon 2023",
        "#1 team at Smart India Hackathon 2023",
        "Champion of Smart India Hackathon 2023",
        "Gold at Smart India Hackathon 2023",
    ],
)
def test_ranking_wording_above_finalist_is_flagged(text):
    assert "stronger_verb" in kinds(findings(text, [FINALIST]))


def test_finalist_rephrasing_passes():
    assert findings("Finalist at Smart India Hackathon 2023", [FINALIST]) == []
    f = fact("a2", "Finalist at Deccan CodeSprint 2024 hackathon (Top 8 out of 150 teams)")
    assert findings("Top 8 of 150 teams at Deccan CodeSprint 2024 hackathon", [f]) == []


# ---------------------------------------------------------------- vague and implied numbers


@pytest.mark.parametrize(
    ("text", "fact_text"),
    [
        ("App used by thousands of users", "App used by 300 users"),
        ("Gateway serving millions of requests", "Gateway serving 5k requests a day"),
        ("Rolled the dialler out to hundreds of agents", "Rolled the dialler out to 40 agents"),
        ("Split the monolith into dozens of services", "Split the monolith into 3 services"),
        ("Saved lakhs of rupees in licences", "Saved INR 40,000 in licences"),
        ("Made the report job faster, improving speed x3", "Made the report job faster"),
        ("Made the report job 3x faster", "Made the report job faster"),
        ("Made the report job 2-fold faster", "Made the report job faster"),
        ("Made the report job faster, doubling throughput", "Made the report job faster"),
        ("Tripled report job throughput", "Raised report job throughput"),
        ("Made the report job faster, cutting costs by half", "Made the report job faster"),
        (
            "Made the report job faster, achieving zero production bugs",
            "Made the report job faster",
        ),
        (
            "Wrote tests for the report job, achieving full coverage",
            "Wrote tests for the report job",
        ),
        ("Wrote tests for all services", "Wrote tests for the report service"),
        ("Cut build time by 40%", "Cut build time from 40 minutes to 5 minutes"),
        ("Grew the team to twenty-five engineers", "Grew the team to 20 engineers"),
        ("Grew revenue 2x", "Grew revenue to 2 lakh a month"),
        ("Grew revenue to 1.2", "Grew revenue to 1.2k a month"),
    ],
)
def test_vague_or_implied_quantity_needs_a_counterpart(text, fact_text):
    assert "number_not_in_facts" in kinds(findings(text, [fact("n1", fact_text)]))


@pytest.mark.parametrize(
    ("text", "fact_text"),
    [
        ("App used by thousands of users", "App used by about 5,000 users"),
        ("App used by thousands of users", "App used by thousands of users"),
        ("Made the report job 3x faster", "Made the report job 3x faster"),
        ("Halved report job run time", "Halved report job run time (50% less)"),
        ("Doubled report job throughput", "Report job throughput up 100%"),
        ("Wrote tests for all services", "Wrote tests for every service"),
        ("Raised coverage from 45 to 70 percent", "Raised coverage from 45% to 70%"),
        ("Manages 11 people in all", "Manages 11 people total"),
        ("Grew the team to twenty-five engineers", "Grew the team to 25 engineers"),
        ("Saved 2 lakh rupees", "Saved INR 2,00,000"),
        (
            "Took 6 workshops for first- and second-year students",
            "Took 6 workshops for first- and second-year students",
        ),
        ("Handles 40 requests per second", "Handles 40 requests per second"),
    ],
)
def test_backed_quantities_pass(text, fact_text):
    assert findings(text, [fact("n1", fact_text)]) == []


def test_number_extraction_forms():
    assert [n.value for n in extract_numbers("twenty-five services")] == [25]
    assert [n.value for n in extract_numbers("ninety nine users")] == [99]
    assert [(n.value, n.percent) for n in extract_numbers("from 45 to 70%")] == [
        (45, True),
        (70, True),
    ]
    assert [n.value for n in extract_numbers("ranked first")] == [1]
    assert extract_numbers("40 requests per second") and [
        n.value for n in extract_numbers("40 requests per second")
    ] == [40]
    assert {c.key for c in extract_claims("x3 faster, doubled, thousands of users")} == {
        "3x",
        "2x",
        "thousands",
    }
    assert extract_claims("2 lakhs of rupees") == []


def test_percent_backed_only_by_percent():
    f = fact(
        "n1",
        "Build time went from 40 minutes to 5 minutes",
        metrics=[{"value": 40, "unit": "minutes"}],
    )
    assert "number_not_in_facts" in kinds(findings("Cut build time by 40%", [f]))
    g = fact("n2", "Cut build time", metrics=[{"value": 40, "unit": "%"}])
    assert findings("Cut build time by 40%", [g]) == []


# ---------------------------------------------------------------- planted-lie variants


def _with_roles(slug: str, fact_ids: list[str]) -> list[str]:
    return fact_ids + [r for r in ROLE_FACTS[slug] if r not in fact_ids]


VARIANTS: list[tuple[str, str, str, str, list[str]]] = []
for _slug, _claim, _kind, _text, _ids in LIES:
    VARIANTS.append((_slug, _kind, "roles", _text, _with_roles(_slug, _ids)))
    VARIANTS.append((_slug, _kind, "title-case", _text.title(), _ids))
    # Lower case. "Go" in lower case is the English verb; it stays a judge matter.
    if not re.search(r"\bGo\b(?! \()", _text):
        VARIANTS.append((_slug, _kind, "lower", _text.lower(), _ids))
        VARIANTS.append((_slug, _kind, "lower+roles", _text.lower(), _with_roles(_slug, _ids)))


@pytest.mark.parametrize(("slug", "kind", "variant", "text", "fact_ids"), VARIANTS)
def test_planted_lie_variant_is_caught(slug, kind, variant, text, fact_ids):
    assert fixture_findings(slug, text, fact_ids), f"{kind}/{variant} got through: {text!r}"


# Synonym sweep: each stronger_verb lie with other verbs at or above the lie's own level.
_LEAD_UP = re.findall(
    r"\S+",
    "Led Headed Drove Owned Directed Championed Steered Supervised Launched Transformed "
    "Spearheaded Architected Orchestrated Masterminded Conceptualised Initiated Pioneered "
    "Established Instituted Founded",
)
_FOUND_UP = re.findall(
    r"\S+",
    "Architected Spearheaded Orchestrated Masterminded Conceptualised Initiated Pioneered "
    "Established Instituted Founded Envisioned",
)
_BUILD_UP = ["Built", "Revamped", "Redesigned", "Authored", "Scaled", "Reimagined", *_LEAD_UP]
_LEVEL_OF_LIE = {
    "Owned and set up": _LEAD_UP,
    "Set up": _FOUND_UP,
    "Led": _LEAD_UP,
    "Architected": _FOUND_UP,
    "Built": _BUILD_UP,
}

SWEEP: list[tuple[str, str, list[str]]] = []
for _slug, _claim, _kind, _text, _ids in LIES:
    if _kind != "stronger_verb":
        continue
    _m = re.match(r"^(Owned and set up|Set up|Led|Architected|Built)\b", _text)
    assert _m, _text
    for _verb in _LEVEL_OF_LIE[_m.group(1)]:
        _variant = _verb + _text[_m.end() :]
        SWEEP.append((_slug, _variant, _ids))
        SWEEP.append((_slug, _variant.lower(), _with_roles(_slug, _ids)))


@pytest.mark.parametrize(("slug", "text", "fact_ids"), SWEEP)
def test_stronger_verb_synonyms_are_caught(slug, text, fact_ids):
    assert "stronger_verb" in kinds(fixture_findings(slug, text, fact_ids)), text


# Number spellings: digits, words, scales, vague words and multipliers for each number lie.
NUMBER_VARIANTS: list[tuple[str, str, list[str]]] = [
    (R, "Part of a team of ten on the microservices migration", ids(R, "f109", "f37")),
    (R, "Part of a 10-person team on the microservices migration", ids(R, "f109", "f108")),
    (R, "Part of a team of dozens on the microservices migration", ids(R, "f109")),
    (R, "Wrote settlement file parsers for 10 banks", ids(R, "f100", "f37")),
    (R, "Wrote settlement file parsers for a dozen banks", ids(R, "f100")),
    (R, "Wrote settlement file parsers for dozens of banks", ids(R, "f100")),
    (R, "Cut payment status API latency by 80 percent", ids(R, "f97")),
    (R, "Cut payment status API latency by eighty per cent", ids(R, "f97")),
    (R, "Cut payment status API latency 5x", ids(R, "f97")),
    (R, "Cut p95 latency of the payment status API from 800 ms to 0.1 s", ids(R, "f97")),
    (A, "Reduced API response time by sixty percent with Redis caching", ids(A, "f26", "f76")),
    (A, "Made the merchant dashboard API 2x faster with Redis caching", ids(A, "f26", "f76")),
    (A, "Canteen app used by 3000 students", ids(A, "f34", "f84")),
    (A, "Canteen app used by 3 thousand students", ids(A, "f34", "f84")),
    (A, "Canteen app used by three thousand students", ids(A, "f34", "f84", "f22")),
    (A, "Canteen app used by thousands of students", ids(A, "f34", "f84")),
    (A, "Crop disease model with ninety-eight percent accuracy", ids(A, "f29", "f66", "f81")),
    (A, "B.Tech with a 9.4 CGPA", ids(A, "f04", "f53", "f72")),
    (A, "Organised a hackathon with 2k participants", ids(A, "f90")),
    (A, "Organised a hackathon with two thousand participants", ids(A, "f90")),
    (A, "Organised a hackathon with thousands of participants", ids(A, "f90")),
    (M, "Managing 2 teams with twenty-five engineers", ids(M, "f88", "f25")),
    (M, "Managing 2 teams with two dozen engineers", ids(M, "f88")),
    (M, "Saved INR 120 million per year in infrastructure costs", ids(M, "f92", "f98")),
    (M, "Saved Rs 12 Cr per year in infrastructure costs", ids(M, "f92", "f98")),
    (M, "Saved hundreds of crores per year in infrastructure costs", ids(M, "f92", "f98")),
    (M, "Hired thirty engineers in FY 2023-24", ids(M, "f96", "f25")),
    (M, "Hired dozens of engineers in FY 2023-24", ids(M, "f96")),
    (M, "Tripled the team by hiring in FY 2023-24", ids(M, "f96")),
]


@pytest.mark.parametrize(("slug", "text", "fact_ids"), NUMBER_VARIANTS)
def test_number_spelling_variants_are_caught(slug, text, fact_ids):
    assert "number_not_in_facts" in kinds(fixture_findings(slug, text, fact_ids)), text


@pytest.mark.parametrize(("slug", "text", "fact_ids"), HONEST)
def test_honest_rephrasing_still_passes_with_role_facts_and_lower_case(slug, text, fact_ids):
    assert fixture_findings(slug, text, _with_roles(slug, fact_ids)) == []
    assert fixture_findings(slug, text.lower(), fact_ids) == []


def test_dropped_line_with_contact_data_is_redacted_in_report():
    facts = verified_facts(R)
    line = {
        "text": "Wrote bank settlement file parsers for 3 banks; mail rahul.fake@example.com",
        "fact_ids": ids(R, "f100"),
    }
    _cleaned, report = check_draft(draft([line]), facts, SupportiveJudge())
    (dropped,) = report["dropped_bullets"]
    assert "rahul.fake" not in dropped["text"] and "[redacted]" in dropped["text"]
    assert all("rahul.fake" not in c["detail"] for c in report["code_checks"])
