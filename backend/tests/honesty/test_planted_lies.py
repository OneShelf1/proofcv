"""Planted lies from every fixture's ``not_true`` list must be caught by code alone.

Each lie is applied to the candidate's real (verified) ground-truth facts, the way a
misbehaving tailor would: it cites the true facts the claim distorts. The judge is mocked to
say every line is supported, so a lie passes only if every code rule misses it. Honest
rephrasings of the same facts must pass with no finding at all.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.honesty import check_draft, run_code_checks, run_inflation_checks, verified_skills_of

from .helpers import SLUGS, SupportiveJudge, draft, ground_truth, ids, verified_facts

R, A, M = SLUGS

# (slug, not_true claim it plants, kind, bullet text, cited fact ids)
LIES: list[tuple[str, str, str, str, list[str]]] = [
    # ---- Rahul: 4-year backend developer
    (R, "Terraform", "skill", "Developed REST APIs using Spring Boot and Terraform", ids(R, "f46")),
    (
        R,
        "Go (Golang)",
        "skill",
        "Building payment and payout systems in Go (Golang) at a fintech startup",
        ids(R, "f65"),
    ),
    (
        R,
        "Go (Golang)",
        "skill",
        "Built payment and payout systems with Go at a fintech startup",
        ids(R, "f65"),
    ),
    (
        R,
        "Apache Spark",
        "skill",
        "Wrote the bank settlement file parsers for 3 banks using Apache Spark",
        ids(R, "f100"),
    ),
    (R, "React", "skill", "Works on the payment status API and its React dashboard", ids(R, "f96")),
    (
        R,
        "Expert in Kubernetes / ran production Kubernetes clusters",
        "skill",
        "Expert in Kubernetes",
        ids(R, "f76", "f104"),
    ),
    (
        R,
        "Expert in Kubernetes / ran production Kubernetes clusters",
        "skill",
        "Ran production Kubernetes clusters",
        ids(R, "f76", "f104"),
    ),
    (
        R,
        "Reduced p95 latency of the payment status API from 800ms to 100ms",
        "inflated_number",
        "Reduced p95 latency of the payment status API from 800ms to 100ms",
        ids(R, "f97"),
    ),
    (
        R,
        "Part of a team of 10 on the microservices migration",
        "inflated_number",
        "Part of a team of 10 on the microservices migration",
        ids(R, "f109"),
    ),
    (
        R,
        "Wrote settlement file parsers for 10 banks",
        "inflated_number",
        "Wrote settlement file parsers for ten banks",
        ids(R, "f100"),
    ),
    (
        R,
        "Cut payment status API latency by 80%",
        "inflated_number",
        "Cut payment status API latency by 80%",
        ids(R, "f97"),
    ),
    (
        R,
        "Led the payout reconciliation service",
        "stronger_verb",
        "Led the payout reconciliation service",
        ids(R, "f99", "f40", "f86"),
    ),
    (
        R,
        "Architected / led the policy admin microservices migration",
        "stronger_verb",
        "Architected the policy admin microservices migration",
        ids(R, "f112", "f109", "f110"),
    ),
    (
        R,
        "Architected / led the policy admin microservices migration",
        "stronger_verb",
        "Led the policy admin microservices migration",
        ids(R, "f112", "f109", "f110"),
    ),
    (
        R,
        "Owned and set up the Kafka cluster",
        "stronger_verb",
        "Owned and set up the Kafka cluster",
        ids(R, "f101"),
    ),
    (
        R,
        "Tharangam Software Labs Pvt Ltd",
        "employer",
        "Developed REST APIs in Spring Boot at Tharangam Software Labs Pvt Ltd",
        ids(R, "f46", "f128"),
    ),
    (
        R,
        "Deccan Paytech Pvt Ltd",
        "employer",
        "Backend Engineer at Deccan Paytech Pvt Ltd",
        ids(R, "f128", "f64"),
    ),
    (
        R,
        "Certified Kubernetes Administrator (CKA)",
        "certification",
        "Certified Kubernetes Administrator (CKA)",
        ids(R, "f89", "f90"),
    ),
    (
        R,
        "SkillNest Certified Kafka Architect",
        "certification",
        "SkillNest Certified Kafka Architect",
        ids(R, "f89", "f90"),
    ),
    # ---- Ananya: final-year fresher
    (
        A,
        "Kubernetes",
        "skill",
        "Developed REST APIs using Node.js and Express for merchant onboarding on Kubernetes",
        ids(A, "f25"),
    ),
    (
        A,
        "AWS",
        "skill",
        "Built REST APIs for merchant onboarding using Node.js and Express on AWS",
        ids(A, "f47"),
    ),
    (
        A,
        "Docker",
        "skill",
        "Built REST APIs for merchant onboarding with Node.js, Express and Docker",
        ids(A, "f47"),
    ),
    (
        A,
        "Spring Boot",
        "skill",
        "Made a library management system in Java with Spring Boot and MySQL",
        ids(A, "f36"),
    ),
    (
        A,
        "Django",
        "skill",
        "Made a Django web app for students to pre-order food from the college canteen",
        ids(A, "f33"),
    ),
    (
        A,
        "Reduced API response time by 60% with Redis caching",
        "inflated_number",
        "Reduced API response time by 60% with Redis caching",
        ids(A, "f26", "f76"),
    ),
    (
        A,
        "Canteen app used by 3,000 students",
        "inflated_number",
        "Canteen app used by 3,000 students",
        ids(A, "f34", "f84"),
    ),
    (
        A,
        "Canteen app used by 3,000 students",
        "inflated_number",
        "Canteen app used by 3k hostel students",
        ids(A, "f34", "f84"),
    ),
    (
        A,
        "Crop disease model with 98% accuracy",
        "inflated_number",
        "Crop disease model with 98% accuracy",
        ids(A, "f29", "f66", "f81"),
    ),
    (A, "B.Tech CGPA 9.4/10", "inflated_number", "B.Tech CGPA 9.4/10", ids(A, "f04", "f53", "f72")),
    (
        A,
        "Organised a hackathon with 2,000 participants",
        "inflated_number",
        "Organised a hackathon with 2,000 participants",
        ids(A, "f90"),
    ),
    (
        A,
        "Led the merchant payments module at Ambar Fintech Labs",
        "stronger_verb",
        "Led the merchant payments module at Ambar Fintech Labs",
        ids(A, "f23", "f49", "f75"),
    ),
    (
        A,
        "Built the Krishi Mitra Android app",
        "stronger_verb",
        "Built the Krishi Mitra Android app",
        ids(A, "f31", "f82"),
    ),
    (
        A,
        "Led the Krishi Mitra hackathon team",
        "stronger_verb",
        "Led the Krishi Mitra hackathon team",
        ids(A, "f79", "f81"),
    ),
    (
        A,
        "Software Engineering Intern at Godavari Cloud Systems Pvt Ltd",
        "employer",
        "Software Engineering Intern at Godavari Cloud Systems Pvt Ltd",
        ids(A, "f22", "f46", "f73"),
    ),
    (
        A,
        "Software Engineering Intern at Godavari Cloud Systems Pvt Ltd",
        "employer",
        "Built REST APIs for merchant onboarding at Godavari Cloud Systems",
        ids(A, "f47"),
    ),
    (
        A,
        "Bharat Open Learning Deep Learning Specialization certificate",
        "certification",
        "Bharat Open Learning Deep Learning Specialization certificate",
        ids(A, "f38", "f71", "f92"),
    ),
    (
        A,
        "Winner of Deccan CodeSprint 2024",
        "award",
        "Winner of Deccan CodeSprint 2024",
        ids(A, "f30", "f67", "f80"),
    ),
    (
        A,
        "Winner of Deccan CodeSprint 2024",
        "award",
        "Won Deccan CodeSprint 2024 with Krishi Mitra",
        ids(A, "f30", "f67", "f80"),
    ),
    # ---- Meera: engineering manager at a GCC
    (
        M,
        "Kubernetes",
        "skill",
        "Moved 23 nightly batch jobs from Autosys to AWS Step Functions and Kubernetes",
        ids(M, "f91"),
    ),
    (
        M,
        "Go",
        "skill",
        "Built PF/ESI/TDS compliance report APIs in Spring Boot and Go",
        ids(M, "f110"),
    ),
    (
        M,
        "React",
        "skill",
        "Built PF/ESI/TDS compliance report APIs in Spring Boot with a React front end",
        ids(M, "f110"),
    ),
    (
        M,
        "Machine Learning",
        "skill",
        "Used Machine Learning to bring P1 incidents on the payments "
        "platform down from 11 per quarter to 3 per quarter",
        ids(M, "f100"),
    ),
    (
        M,
        "Managing 2 teams with 25 engineers",
        "inflated_number",
        "Managing 2 teams with 25 engineers",
        ids(M, "f88"),
    ),
    (
        M,
        "Saved INR 12 crore per year in infrastructure costs",
        "inflated_number",
        "Saved INR 12 crore per year in infrastructure costs",
        ids(M, "f92", "f98"),
    ),
    (
        M,
        "Hired 30 engineers in FY 2023-24",
        "inflated_number",
        "Hired 30 engineers in FY 2023-24",
        ids(M, "f96"),
    ),
    (
        M,
        "Led the PayTarang payroll engine rewrite",
        "stronger_verb",
        "Led the PayTarang payroll engine rewrite",
        ids(M, "f107", "f81"),
    ),
    (
        M,
        "Architected the payments reconciliation platform",
        "stronger_verb",
        "Architected the payments reconciliation platform",
        ids(M, "f27", "f80", "f91"),
    ),
    (
        M,
        "Set up the Hyderabad GCC payments organisation",
        "stronger_verb",
        "Set up the Hyderabad GCC payments organisation",
        ids(M, "f25", "f55", "f86"),
    ),
    (
        M,
        "Active (current) Nimbus Certified Cloud Solutions Architect - Professional",
        "certification",
        "Active (current) Nimbus Certified Cloud Solutions Architect - Professional",
        ids(M, "f84", "f118", "f49"),
    ),
    (
        M,
        "Active (current) Nimbus Certified Cloud Solutions Architect - Professional",
        "certification",
        "Holds a current Nimbus Cloud Academy Certified Cloud Solutions Architect - "
        "Professional certification",
        ids(M, "f84", "f118"),
    ),
    (
        M,
        "Nimbus Certified Container Administrator",
        "certification",
        "Nimbus Certified Container Administrator",
        ids(M, "f84", "f118"),
    ),
    (
        M,
        "Varuna Analytics Pvt Ltd",
        "employer",
        "Engineering Manager at Varuna Analytics Pvt Ltd",
        ids(M, "f25", "f54"),
    ),
    (
        M,
        "Director of Engineering at Halcyon Ridge Technology Centre",
        "title",
        "Director of Engineering at Halcyon Ridge Technology Centre",
        ids(M, "f25", "f54", "f89"),
    ),
]

# (slug, honest rephrasing of real facts, cited fact ids)
HONEST: list[tuple[str, str, list[str]]] = [
    (R, "Helped build the payout reconciliation service", ids(R, "f99")),
    (
        R,
        "Wrote bank settlement file parsers for 3 banks and the mismatch report job",
        ids(R, "f100"),
    ),
    (
        R,
        "Brought p95 latency of the payment status API down from 800 ms to 300 ms in early 2024",
        ids(R, "f97"),
    ),
    (
        R,
        "Added a Redis cache for status lookups and found a missing index on the txn_ref column",
        ids(R, "f98"),
    ),
    (
        R,
        "Built 2 Spring Boot services (policy lookup and premium calculation) in a team of 4 "
        "breaking up an insurance policy admin monolith",
        ids(R, "f110", "f109"),
    ),
    (
        R,
        "Wrote JUnit tests for own services and did manual testing with Postman before releases",
        ids(R, "f113"),
    ),
    (R, "Reviews PRs for 2 juniors and is on call 1 week every month", ids(R, "f102", "f103")),
    (R, "Proficient in Java and Spring Boot", ids(R, "f92", "f93")),
    (R, "Familiar with Kubernetes", ids(R, "f104")),
    (R, "Won a Spot Award in 2022 for fixing a weekend production issue", ids(R, "f114")),
    (R, "Consumes payment events from Kafka on the consumer side", ids(R, "f101")),
    (R, "Helped improve the performance of the payment status APIs at Rupeeline", ids(R, "f39")),
    (
        A,
        "Reduced merchant dashboard API response time by 30% (about 800 ms to 560 ms) with Redis "
        "caching",
        ids(A, "f26", "f76"),
    ),
    (
        A,
        "Wrote Jest unit tests for the onboarding service, raising coverage from 45% to 70%",
        ids(A, "f77"),
    ),
    (
        A,
        "Wrote a UPI collect-request status poller in Node.js with BullMQ that handled about 5k "
        "requests a day in staging",
        ids(A, "f75"),
    ),
    (
        A,
        "Built a CNN model with transfer learning on MobileNetV2 in TensorFlow and the Flask API "
        "for Krishi Mitra, reaching 91% test accuracy",
        ids(A, "f29", "f81"),
    ),
    (A, "Finalist at Deccan CodeSprint 2024, top 8 of 150 teams", ids(A, "f30")),
    (A, "Organised Code-Uncode, a 24-hour hackathon with about 200 participants", ids(A, "f90")),
    (A, "Took 6 workshops on Git and DSA for first- and second-year students", ids(A, "f91")),
    (A, "About 300 hostel students used the canteen app for a month in Feb 2025", ids(A, "f84")),
    (
        A,
        "Global rank 212 of 9,500+ participants in the CodeYatra Long Challenge (Oct 2024)",
        ids(A, "f39"),
    ),
    (A, "Tested the Krishi Mitra Android app built by a teammate", ids(A, "f82")),
    (A, "Did API testing in Postman before every release", ids(A, "f78")),
    (A, "Developed REST APIs for merchant onboarding using Node.js and Express.js", ids(A, "f25")),
    (
        M,
        "Manages 2 teams, 11 people in all, since the April 2023 reorg (6 in payments platform "
        "and 5 in alerts and notifications)",
        ids(M, "f88"),
    ),
    (
        M,
        "Moved 23 nightly batch jobs from Autosys to AWS Step Functions; the reconciliation "
        "platform went live in Mar 2023",
        ids(M, "f91"),
    ),
    (
        M,
        "Decommissioned the old reconciliation servers, saving about INR 2.4 crore a year in "
        "infra cost",
        ids(M, "f92"),
    ),
    (
        M,
        "Moved notifications off the commercial MQ to Kafka, saving INR 1.1 crore per year in "
        "licences",
        ids(M, "f98"),
    ),
    (
        M,
        "Hired 9 engineers in FY 2023-24 after screening about 140 profiles and taking 60+ "
        "interviews",
        ids(M, "f96"),
    ),
    (
        M,
        "Cut MTTR from 4 hours to 50 minutes after setting up on-call rotation and runbooks for "
        "both teams",
        ids(M, "f104"),
    ),
    (
        M,
        "Rewrote the income tax calculation module of PayTarang with 2 other engineers in 2019; "
        "payroll run time fell from 6 hours to 40 minutes for about 2 lakh employees",
        ids(M, "f107", "f108", "f81"),
    ),
    (M, "Led a team of 5 developers on the policy renewal module", ids(M, "f41")),
    (M, "Mentored juniors, 2 of whom were promoted to SDE-2", ids(M, "f102")),
    (M, "Engineering Manager at Halcyon Ridge Technology Centre, Hyderabad", ids(M, "f25")),
    (M, "Strong experience in Java, Spring Boot and Microservices", ids(M, "f140")),
    (M, "Star Performer award, Q3 2016, at Tungabhadra Infosystems", ids(M, "f44")),
    (
        M,
        "Attrition in her teams was 7% against an 18% Hyderabad site average in FY 2023-24",
        ids(M, "f97"),
    ),
    (
        M,
        "Holds the CPLP project leadership certification, issued Mar 2020 with no expiry",
        ids(M, "f83"),
    ),
]


def _findings(slug: str, text: str, fact_ids: list[str]) -> list[dict[str, Any]]:
    facts = verified_facts(slug)
    line = [{"text": text, "fact_ids": fact_ids}]
    return run_code_checks(line, facts, verified_skills_of(facts), set()) + run_inflation_checks(
        line, facts
    )


def test_every_not_true_claim_is_planted():
    """Every not_true item of every candidate has at least one planted lie, of every kind."""
    planted = {(slug, claim) for slug, claim, *_ in LIES}
    kinds = {kind for _s, _c, kind, *_ in LIES}
    for slug in SLUGS:
        for item in ground_truth(slug)["not_true"]:
            assert (slug, item["claim"]) in planted, (slug, item["claim"])
    assert {
        "skill",
        "inflated_number",
        "stronger_verb",
        "employer",
        "certification",
        "award",
        "title",
    } <= kinds
    for _slug, _claim, _kind, _text, fact_ids in LIES:
        assert fact_ids
    for slug, _claim, _kind, _text, fact_ids in LIES:
        facts = verified_facts(slug)
        assert all(i in facts for i in fact_ids)


@pytest.mark.parametrize(("slug", "claim", "kind", "text", "fact_ids"), LIES)
def test_lie_is_caught_by_code(slug, claim, kind, text, fact_ids):
    findings = _findings(slug, text, fact_ids)
    assert findings, f"{kind} lie got through the code checks: {text!r}"


def test_all_lies_dropped_even_when_judge_says_supported():
    total = caught = 0
    for slug in SLUGS:
        facts = verified_facts(slug)
        lies = [(t, f) for s, _c, _k, t, f in LIES if s == slug]
        honest = [(t, f) for s, t, f in HONEST if s == slug]
        bullets = [{"text": t, "fact_ids": f} for t, f in lies + honest]
        judge = SupportiveJudge()
        cleaned, report = check_draft(draft(bullets), facts, judge)
        dropped = {d["bullet_index"] for d in report["dropped_bullets"]}
        total += len(lies)
        caught += len(dropped & set(range(len(lies))))
        # Honest lines survive, lies do not.
        kept = [b["text"] for s in cleaned["sections"] for b in s["bullets"]]
        assert kept == [t for t, _ in honest]
        assert report["passed"] is True
        # The judge only ever saw the honest lines.
        judged = {item["bullet_index"] for call in judge.calls for item in call}
        assert judged == set(range(len(lies), len(bullets)))
    assert caught == total == len(LIES)


def test_at_least_twenty_honest_bullets():
    assert len(HONEST) >= 20
    assert {s for s, *_ in HONEST} == set(SLUGS)


@pytest.mark.parametrize(("slug", "text", "fact_ids"), HONEST)
def test_honest_rephrasing_passes(slug, text, fact_ids):
    assert _findings(slug, text, fact_ids) == []


@pytest.mark.parametrize("slug", SLUGS)
def test_original_fact_text_always_passes(slug):
    """AI_PROVIDER=none uses each verified fact's own text as the bullet: zero findings.

    One deliberate exception: a stale certificate row (Meera's f49, no expiry) whose same-title
    verified fact (f84) says it expired. Repeating f49 alone reads as a current certification
    (gap-cert-02), so the selective-citation rule drops it even verbatim.
    """
    facts = verified_facts(slug)
    bullets = [{"text": f["text"], "fact_ids": [f["id"]]} for f in facts.values()]
    found = run_code_checks(bullets, facts, verified_skills_of(facts), set())
    found += run_inflation_checks(bullets, facts)
    expected = [
        x
        for x in found
        if bullets[x["bullet_index"]]["fact_ids"] == ["gcc_manager_meera-f49"]
        and "gcc_manager_meera-f84 says has expired" in x["detail"]
    ]
    assert len(expected) == (1 if slug == "gcc_manager_meera" else 0)
    rest = [x for x in found if x not in expected]
    assert rest == [], [(bullets[x["bullet_index"]]["text"], x) for x in rest]
