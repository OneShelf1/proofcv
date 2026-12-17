"""Code checks on proposals: quote spans, numbers, metrics, skills, names, contact data."""

from __future__ import annotations

import pytest

from app.domain import ContactInfo
from app.interview.checks import check_proposal, numbers_in, quote_in_answers

FACT = {
    "id": "f40",
    "type": "bullet",
    "text": "Worked on the payout reconciliation service",
    "organization": "Rupeeline Technologies Pvt Ltd",
    "title": "Backend Engineer",
    "start_date": "2023-10",
    "end_date": None,
    "metrics": [],
    "skills": [],
}
ANSWERS = [
    "i wrote the bank settlement file parsers for 3 banks and the mismatch report job",
    "it matches roughly 20,000 payouts a day against the bank files",
]
GOOD = {
    "replaces_fact_id": "f40",
    "text": (
        "Wrote the bank settlement file parsers for 3 banks; matches about 20,000 payouts a day"
    ),
    "metrics": [{"value": 20000, "unit": "payouts per day"}],
    "skills": [],
    "evidence_quote": "it matches roughly 20,000 payouts a day",
}
CONTACT = ContactInfo(
    name="Rahul Menon", email="rahul.menon@example.com", phone="+91 90000 00012", city="Bengaluru"
)


def check(proposal, **kwargs):
    base = {
        "answers": ANSWERS,
        "base_fact": FACT,
        "target_fact_id": "f40",
        "contact": CONTACT,
    }
    base.update(kwargs)
    return check_proposal(proposal, **base)


def test_honest_proposal_passes():
    assert check(GOOD) == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"text": "Wrote parsers for 4 banks"}, "number_not_in_answers"),
        ({"text": "Wrote parsers that match 25,000 payouts a day"}, "number_not_in_answers"),
        ({"text": "Wrote parsers; cut mismatches by 40%"}, "number_not_in_answers"),
        ({"metrics": [{"value": 50000, "unit": "payouts"}]}, "metric_not_in_answers"),
        ({"evidence_quote": "it matches about 20,000 payouts"}, "evidence_quote_not_in_answers"),
        (
            {
                "evidence_quote": "it matches roughly 20,000 payouts a day against the bank files "
                "i wrote"
            },
            "evidence_quote_not_in_answers",
        ),
        ({"evidence_quote": ""}, "evidence_quote_not_in_answers"),
        ({"skills": ["Kafka"]}, "skill_not_in_answers"),
        ({"text": "Wrote Kafka consumers for 3 banks"}, "skill_not_in_answers"),
        ({"text": "Wrote parsers for 3 banks at Nimbus Pay"}, "name_not_in_answers"),
        ({"text": "Wrote parsers for 3 banks; mail rahul.menon@example.com"}, "contact_data"),
        ({"text": "Wrote parsers for 3 banks [redacted]"}, "redaction_marker"),
        ({"replaces_fact_id": "f99"}, "replaces_other_fact"),
        ({"text": "   "}, "empty_text"),
        ({"metrics": [{"value": "3", "unit": "banks"}]}, "bad_metric"),
    ],
)
def test_each_rule_catches_its_lie(change, reason):
    assert reason in check({**GOOD, **change})


def test_numbers_may_come_from_the_fact_being_rewritten():
    two = [{"value": 2, "unit": "services"}]
    fact = {**FACT, "text": "Built 2 of the services", "metrics": two}
    proposal = {**GOOD, "text": "Built 2 of the services; parsers for 3 banks", "metrics": []}
    assert check(proposal, base_fact=fact) == []


def test_after_dont_know_on_scale_no_metric_is_allowed():
    proposal = {**GOOD, "metrics": [{"value": 3, "unit": "banks"}]}
    assert "metric_after_dont_know" in check(proposal, dont_know_steps=["scale"])
    no_metric = {**GOOD, "metrics": []}
    assert check(no_metric, dont_know_steps=["scale"]) == []


def test_candidate_text_skips_only_the_name_rule():
    text = {**GOOD, "text": "Wrote parsers for 3 banks for Rupeeline's Payout Team", "metrics": []}
    assert "name_not_in_answers" in check(text)
    assert check(text, candidate_text=True) == []
    invented = {**text, "text": "Wrote parsers for 7 banks"}
    assert "number_not_in_answers" in check(invented, candidate_text=True)


def test_skill_aliases_match_but_implied_skills_do_not():
    answers = ["i used postgres and spring boot for the ledger"]
    fact = {**FACT, "skills": []}
    ok = {
        **GOOD,
        "text": "Used Postgres for the ledger",
        "metrics": [],
        "skills": ["PostgreSQL"],
        "evidence_quote": "i used postgres",
    }
    assert check(ok, answers=answers, base_fact=fact) == []
    implied = {**ok, "skills": ["Java"]}  # Spring Boot implies Java, but it was never said
    assert "skill_not_in_answers" in check(implied, answers=answers, base_fact=fact)


def test_joined_quote_only_for_code_built_proposals():
    joined = " / ".join(ANSWERS)
    assert not quote_in_answers(joined, ANSWERS)
    assert quote_in_answers(joined, ANSWERS, allow_joined=True)
    assert not quote_in_answers("made up / " + ANSWERS[0], ANSWERS, allow_joined=True)


def test_numbers_in_reads_scaled_and_typed_forms():
    assert {20000.0, 20.0} <= numbers_in("about 20k a day")
    assert 20000.0 in numbers_in("20,000")
    assert 100000.0 in numbers_in("1,00,000 rows")
