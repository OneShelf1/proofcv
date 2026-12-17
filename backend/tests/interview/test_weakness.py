"""pick_weakest: a code heuristic over bullet/role/project facts."""

from __future__ import annotations

import pytest

from app.interview import pick_weakest, weakness
from tests.interview.helpers import SCRIPTS, SLUGS, fixture_facts, ground_truth


@pytest.mark.parametrize("slug", SLUGS)
def test_picks_five_vague_facts_from_each_fixture(slug):
    facts = fixture_facts(slug)
    picks = pick_weakest(facts)
    assert len(picks) == 5
    vague = set(ground_truth(slug)["vague_bullets"])
    # The answer key's own list of vague bullets: at least 4 of 5 picks are on it, and every
    # pick is weak for a stated reason (vague verb or no number).
    assert sum(p["id"] in vague for p in picks) >= 4
    for pick in picks:
        _score, reasons = weakness(pick)
        assert {"vague_verb", "no_number"} & set(reasons)
        assert pick["type"] in {"bullet", "role", "project"}


@pytest.mark.parametrize("slug", SLUGS)
def test_fixture_picks_are_the_scripted_ones(slug):
    picks = [p["id"] for p in pick_weakest(fixture_facts(slug))]
    scripted = set(SCRIPTS[slug])
    assert set(picks) <= scripted


def test_vague_verbs_rank_above_specific_bullets():
    facts = [
        {"id": "a", "type": "bullet", "text": "Wrote JUnit tests for 2 services", "skills": []},
        {"id": "b", "type": "bullet", "text": "Worked on payments", "skills": []},
        {"id": "c", "type": "bullet", "text": "Responsible for testing", "skills": []},
        {"id": "d", "type": "bullet", "text": "Helped with the release", "skills": []},
    ]
    assert [p["id"] for p in pick_weakest(facts)] == ["b", "c", "d"]


@pytest.mark.parametrize(
    "phrase",
    [
        "worked on",
        "involved in",
        "responsible for",
        "helped",
        "assisted",
        "part of",
        "handled",
    ],
)
def test_every_named_vague_verb_is_detected(phrase):
    fact = {"type": "bullet", "text": f"{phrase.capitalize()} the onboarding service", "skills": []}
    assert "vague_verb" in weakness(fact)[1]


def test_rejected_private_and_other_types_are_never_picked():
    facts = [
        {"id": "r", "type": "bullet", "text": "Worked on payments", "status": "rejected"},
        {"id": "p", "type": "bullet", "text": "Helped on payroll", "visibility": "private"},
        {"id": "s", "type": "skill", "text": "Handled Java"},
        {"id": "e", "type": "education", "text": "Part of the B.Tech batch"},
        {"id": "ok", "type": "role", "text": "Worked on support as intern", "status": "verified"},
    ]
    assert [p["id"] for p in pick_weakest(facts)] == ["ok"]


def test_fewer_than_five_when_fewer_qualify_and_n_is_respected():
    facts = [
        {"id": "1", "type": "bullet", "text": "Worked on payments"},
        {"id": "2", "type": "bullet", "text": "Cut p95 latency from 800ms to 300ms with Redis"},
    ]
    assert [p["id"] for p in pick_weakest(facts)] == ["1"]
    assert pick_weakest(facts, n=0) == []
    topics = ["payroll", "billing", "search", "alerts", "ledger", "refunds", "kyc", "audit"]
    many = [{"id": t, "type": "bullet", "text": f"Helped with {t}"} for t in topics]
    assert len(pick_weakest(many, n=3)) == 3


def test_near_duplicates_are_asked_about_once():
    facts = [
        {"id": "a", "type": "bullet", "text": "Worked on a microservices migration project"},
        {"id": "b", "type": "bullet", "text": "Involved in microservices migration project"},
        {"id": "c", "type": "bullet", "text": "Handled production support tickets"},
    ]
    picked = [p["id"] for p in pick_weakest(facts)]
    assert len(picked) == 2
    assert "c" in picked
    assert len({"a", "b"} & set(picked)) == 1


def test_trait_lines_are_not_interview_targets():
    facts = [{"id": "t", "type": "bullet", "text": "Hard working, quick learner, team player"}]
    assert pick_weakest(facts) == []
