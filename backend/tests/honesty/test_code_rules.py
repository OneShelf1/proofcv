"""Unit tests for each deterministic honesty rule, on small hand-made fictional facts."""

from __future__ import annotations

from typing import Any

import pytest

from app.honesty import (
    claimed_titles,
    extract_numbers,
    fact_numbers,
    find_skills,
    run_code_checks,
    run_inflation_checks,
    skill_keys,
)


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


def checks(
    text: str,
    facts: list[dict[str, Any]],
    verified: set[str] | None = None,
    names: set[str] | None = None,
) -> list[dict[str, Any]]:
    by_id = {f["id"]: f for f in facts}
    line = [{"text": text, "fact_ids": [f["id"] for f in facts]}]
    return run_code_checks(line, by_id, verified or set(), names or set())


def rules(text: str, facts: list[dict[str, Any]], **kw: Any) -> list[str]:
    return [c["rule"] for c in checks(text, facts, **kw)]


def inflation(text: str, facts: list[dict[str, Any]], today: str = "2026-12") -> list[str]:
    by_id = {f["id"]: f for f in facts}
    line = [{"text": text, "fact_ids": [f["id"] for f in facts]}]
    return [x["issue"] for x in run_inflation_checks(line, by_id, today=today)]


# ---------------------------------------------------------------- numbers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,200 users", [1200]),
        ("1200 users", [1200]),
        ("1.2k users", [1200]),
        ("1.2 k users", [1200]),
        ("1,20,000 rows", [120000]),
        ("12 lakh rows", [1200000]),
        ("INR 1.2 crore", [12000000]),
        ("2.4 Cr saved", [24000000]),
        ("3 million events", [3000000]),
        ("team of four", [4]),
        ("twelve services", [12]),
        ("cut by 30%", [30]),
        ("from 800-300 ms", [800, 300]),
        ("from 800ms to 300ms", [800, 300]),
        ("p95 latency", [95]),
        ("FY 2023-24", [2023, 2024]),
        ("FY24 appraisal", [2023, 2024]),
        ("2017-2021", [2017, 2021]),
        ("9,500+ participants", [9500]),
        ("CGPA 8.4/10", [8.4, 10]),
        ("6th semester", [6]),
        ("one of the services", []),
        ("EC2 and S3 on MobileNetV2", []),
        ("Q3 2016", [2016]),
    ],
)
def test_extract_numbers(text, expected):
    assert [n.value for n in extract_numbers(text)] == expected


def test_fact_numbers_include_metrics_scaled_and_dates():
    f = fact(
        "f1",
        "Payroll for approx 2 lakh employees",
        metrics=[{"value": 5, "unit": "thousand requests/day"}],
        start_date="2021-07",
        end_date="2023-09",
    )
    values = fact_numbers(f)
    assert {200000, 5000, 2021, 2023} <= values
    # Months never back a count, and a scaled figure never backs its bare digits.
    assert not {7, 9, 2, 5} & values


@pytest.mark.parametrize(
    "bullet",
    [
        "Served 1,200 merchants",
        "Served 1200 merchants",
        "Served 1.2k merchants",
        "Served about twelve hundred merchants".replace("about twelve hundred", "1200"),
    ],
)
def test_number_forms_match(bullet):
    f = fact("f1", "Onboarding service used by 1200 merchants")
    assert rules(bullet, [f]) == []


def test_lakh_and_crore_match_across_forms():
    f = fact("f1", "Saved approx INR 2.4 crore per year; 2 lakh employees")
    assert rules("Saved INR 2.4 crore a year for 2,00,000 employees", [f]) == []
    assert rules("Saved INR 24 crore a year", [f]) == ["number_not_in_facts"]


def test_inflated_number_is_flagged():
    f = fact("f1", "Team of 4 on the migration", metrics=[{"value": 4, "unit": "people"}])
    assert rules("Part of a team of 10 on the migration", [f]) == ["number_not_in_facts"]
    assert rules("Part of a team of four on the migration", [f]) == []


def test_year_must_match_dates_or_text():
    f = fact("f1", "Built the ledger service", start_date="2022-01", end_date="2023-03")
    assert rules("Built the ledger service in 2022", [f]) == []
    assert rules("Built the ledger service in 2021", [f]) == ["number_not_in_facts"]


def test_percentage_not_derived():
    f = fact("f1", "p95 latency came down from 800ms to 300ms")
    assert rules("Cut p95 latency by 62.5%", [f]) == ["number_not_in_facts"]
    assert rules("Cut p95 latency from 800 ms to 300 ms", [f]) == []


# ---------------------------------------------------------------- skills


def test_skill_aliases_are_canonical():
    assert skill_keys(["Postgres"]) >= {"postgresql"}
    assert skill_keys(["Apache Kafka"]) >= {"kafka"}
    assert skill_keys(["AWS (EC2, S3, Lambda)"]) >= {"aws", "ec2", "s3", "lambda"}
    assert skill_keys(["Agile / Scrum"]) >= {"agile", "scrum"}
    assert skill_keys(["React.js"]) >= {"react"}
    assert skill_keys(["Spring Boot"]) >= {"spring boot", "spring"}


def test_ambiguous_words_need_capitals():
    assert [m.key for m in find_skills("We go live in spring and react to alerts")] == []
    assert [m.key for m in find_skills("Built services in Go and React")] == ["go", "react"]
    assert [m.key for m in find_skills("Go-live planning")] == []


def test_unverified_skill_flagged_and_verified_skill_passes():
    f = fact("f1", "Developed REST APIs using Spring Boot", skills=["Spring Boot", "REST APIs"])
    assert rules("Developed REST APIs using Spring Boot and Kafka", [f]) == ["skill_not_verified"]
    assert rules("Developed REST APIs using Spring Boot and Kafka", [f], verified={"Kafka"}) == []


def test_skill_in_cited_fact_passes_even_if_not_in_skill_list():
    f = fact("f1", "Moved 23 nightly batch jobs from Autosys to AWS Step Functions")
    assert rules("Moved 23 nightly jobs from Autosys to AWS Step Functions", [f]) == []


def test_unknown_tech_like_token_is_flagged():
    f = fact("f1", "Wrote a status poller in Node.js", skills=["Node.js"])
    assert rules("Wrote a status poller in Node.js with BullMQ", [f]) == ["skill_not_verified"]


# ---------------------------------------------------------------- names and titles


def test_unknown_company_is_flagged():
    f = fact("f1", "Developed REST APIs", organization="Kestrel Payments Pvt Ltd")
    assert rules("Developed REST APIs at Kestrel Payments", [f]) == []
    assert rules("Developed REST APIs at Falcon Ledger Pvt Ltd", [f]) == ["name_not_in_facts"]


def test_sentence_initial_verbs_are_not_names():
    f = fact("f1", "Built the refund service")
    assert rules("Shipped the refund service. Simplified the refund flow", [f]) == []


def test_allowed_names_pass():
    f = fact("f1", "Built the refund service")
    assert rules("Built the refund service for Kestrel", [f]) == ["name_not_in_facts"]
    assert rules("Built the refund service for Kestrel", [f], names={"Kestrel"}) == []


def test_claimed_titles():
    assert claimed_titles("Director of Engineering at Halcyon") == ["Director of Engineering"]
    assert claimed_titles("Currently Engineering Manager at Halcyon") == ["Engineering Manager"]
    assert claimed_titles("Reports to the Director of Engineering in Charlotte") == []
    assert claimed_titles("Worked as Senior Software Engineer on payments") == [
        "Senior Software Engineer"
    ]


def test_title_must_match_a_cited_title():
    role = fact(
        "f1",
        "Engineering Manager, Halcyon Ridge",
        type="role",
        title="Engineering Manager",
        organization="Halcyon Ridge",
    )
    boss = fact("f2", "Reports to the Director of Engineering", title="Engineering Manager")
    assert rules("Engineering Manager at Halcyon Ridge", [role]) == []
    assert rules("Director of Engineering at Halcyon Ridge", [role, boss]) == ["name_not_in_facts"]
    assert rules("Sr. Engineering Manager at Halcyon Ridge", [role]) == ["name_not_in_facts"]
    assert rules("Engineering Manager at Halcyon Ridge Bancorp", [role]) == ["name_not_in_facts"]


# ---------------------------------------------------------------- citation


def test_citation_rules():
    by_id = {
        "ok": fact("ok", "Built X"),
        "unv": fact("unv", "Built X", status="unverified"),
        "rej": fact("rej", "Built X", status="rejected"),
        "priv": fact("priv", "Built X", visibility="private"),
    }
    lines = [
        {"text": "Built X", "fact_ids": []},
        {"text": "Built X"},
        {"text": "Built X", "fact_ids": ["unv"]},
        {"text": "Built X", "fact_ids": ["rej"]},
        {"text": "Built X", "fact_ids": ["priv"]},
        {"text": "Built X", "fact_ids": ["ghost"]},
        {"text": "Built X", "fact_ids": ["ok", "unv"]},
        {"text": "Built X", "fact_ids": ["ok"]},
    ]
    out = run_code_checks(lines, by_id, set(), set())
    got = [(c["bullet_index"], c["rule"]) for c in out]
    assert got == [
        (0, "missing_fact_ids"),
        (1, "missing_fact_ids"),
        (2, "unverified_fact"),
        (3, "unverified_fact"),
        (4, "unverified_fact"),
        (5, "unverified_fact"),
        (6, "unverified_fact"),
    ]


def test_bullet_index_can_be_carried_by_the_line():
    out = run_code_checks([{"text": "x", "fact_ids": [], "bullet_index": -1}], {}, set(), set())
    assert out[0]["bullet_index"] == -1


# ---------------------------------------------------------------- inflation ladders


def test_verb_ladder():
    helped = fact("f1", "Helped build the payout reconciliation service (the lead, Arjun, led it)")
    assert inflation("Helped build the payout reconciliation service", [helped]) == []
    assert inflation("Built the payout reconciliation service", [helped]) == ["stronger_verb"]
    assert inflation("Led the payout reconciliation service", [helped]) == ["stronger_verb"]


def test_verb_ladder_ignores_negated_and_passive_verbs():
    f = fact("f1", "Was involved in the migration, not leading it; the TL, Deepa, led it")
    assert inflation("Led the migration", [f]) == ["stronger_verb"]
    g = fact("f2", "The engine rewrite was led by the architect")
    assert inflation("Led the engine rewrite", [g]) == ["stronger_verb"]


def test_lead_title_backs_led():
    f = fact(
        "f1",
        "As Technical Lead had 5 developers reporting for the renewal module",
        title="Technical Lead",
    )
    assert inflation("Led 5 developers on the renewal module", [f]) == []


def test_project_without_verb_backs_built():
    f = fact("f1", "Smart Attendance System: face recognition attendance in Python", type="project")
    assert inflation("Built a face recognition attendance system", [f]) == []
    assert inflation("Architected a face recognition attendance system", [f]) == ["stronger_verb"]


def test_proficiency_ladder():
    f = fact("f1", "Kubernetes: familiar, not expert", type="skill", skills=["Kubernetes"])
    plain = fact("f2", "Java", type="skill", skills=["Java"])
    assert inflation("Familiar with Kubernetes", [f]) == []
    assert inflation("Working knowledge of Kubernetes", [f]) == ["stronger_verb"]
    assert inflation("Expert in Kubernetes", [f]) == ["stronger_verb"]
    assert inflation("Proficient in Java", [plain]) == []
    assert inflation("Expert in Java", [plain]) == ["stronger_verb"]


def test_achievement_ladder():
    finalist = fact("f1", "Finalist at a hackathon (top 8 out of 150 teams)", type="award")
    spot = fact("f2", "Spot award 2022 for fixing a production issue", type="award")
    assert inflation("Finalist at the hackathon, top 8 of 150 teams", [finalist]) == []
    assert inflation("Winner of the hackathon", [finalist]) == ["stronger_verb"]
    assert inflation("Runner-up at the hackathon", [finalist]) == ["stronger_verb"]
    assert inflation("Won a Spot award in 2022", [spot]) == []


def test_expired_certification_called_current():
    cert = fact(
        "f1",
        "Cloud Architect certificate, issued Dec 2021, expired Dec 2024",
        type="certification",
        start_date="2021-12",
        end_date="2024-12",
    )
    assert inflation("Cloud Architect certificate (Dec 2021 to Dec 2024)", [cert]) == []
    assert inflation("Holds a current Cloud Architect certificate", [cert]) == [
        "unsupported_meaning"
    ]
    live = fact(
        "f2",
        "Cloud Architect certificate, issued Dec 2021",
        type="certification",
        start_date="2021-12",
        end_date="2027-12",
    )
    assert inflation("Holds a current Cloud Architect certificate", [live]) == []
