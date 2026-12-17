"""Regression tests from review: claim inflation, unit swaps, private form answers, AI questions
after "I don't know", leading questions, and accepting a second rewrite of one fact.

All data is fictional; only fake providers are used.
"""

from __future__ import annotations

import copy
import json
from datetime import date

import pytest

from app.interview.checks import check_proposal
from app.interview.decisions import build_accepted_fact, mark_decided, supersede_siblings
from app.interview.engine import (
    _LEADING_RE,
    SCRIPTED_QUESTIONS,
    Interviewer,
    asks_for_number,
    new_state,
    strip_private,
    target_answers,
)
from app.interview.errors import AlreadyDecided, ProposalInvalid
from tests.interview.helpers import DK

TODAY = date(2026, 12, 17)
BASE = {
    "id": "f1",
    "type": "bullet",
    "text": "Helped with the payments migration",
    "organization": "Acme Fintech",
    "title": "SDE",
    "start_date": "2021-01",
    "end_date": None,
    "metrics": [],
    "skills": [],
    "status": "verified",
    "visibility": "resume",
}
ANSWERS = [
    "I helped write some migration scripts, team of 4",
    "not sure, a few services",
    "fewer outages",
]
REPLIES = [{"text": a} for a in ANSWERS]


def check(text, *, metrics=(), quote="team of 4", answers=ANSWERS, candidate_text=False):
    proposal = {
        "replaces_fact_id": "f1",
        "text": text,
        "metrics": list(metrics),
        "skills": [],
        "evidence_quote": quote,
    }
    return check_proposal(
        proposal,
        answers=list(answers),
        base_fact=BASE,
        target_fact_id="f1",
        candidate_text=candidate_text,
    )


class OneShotAI:
    """Fixed questions, then one planted proposal (or list of them) for the focus fact."""

    name = "fake"

    def __init__(self, proposals, questions=None):
        self.proposals = proposals if isinstance(proposals, list) else [proposals]
        self.questions = questions or {}
        self.calls = []

    def interview_turn(self, state, **kwargs):
        self.calls.append(copy.deepcopy(state))
        step = state["ask_about"]
        fact_id = state["focus_fact_ids"][0]
        if step == "propose":
            return {"kind": "proposal", "target_fact_id": fact_id, "proposals": self.proposals}
        question = self.questions.get(step, "What did you do there?")
        return {"kind": "question", "target_fact_id": fact_id, "question": question}


def run(provider, replies=REPLIES, base=BASE):
    engine = Interviewer(
        new_state([base["id"]], "ai" if provider else "scripted"), {"f1": base}, provider
    )
    turns = [engine.next_turn()]
    for reply in replies:
        turns.append(engine.answer(**reply))
    return engine, turns


# ---------------------------------------------------------------- inflation (blocker)


def test_honest_rewrite_passes():
    assert check("Helped write migration scripts for the payments migration in a team of 4") == []


@pytest.mark.parametrize(
    "text",
    [
        "Led the payments migration",
        "Architected and owned the payments migration",
        "Expert in payments migration",
        "Shipped 4 products",
        "Made payments 4x faster",
        "Eliminated all outages",
    ],
)
def test_stronger_verbs_and_self_ratings_are_dropped(text):
    assert "stronger_verb" in check(text)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Cut outages by 4%", "number_not_in_answers"),
        ("Made payments 4x faster", "number_not_in_answers"),
        ("Eliminated all outages", "number_not_in_answers"),
        ("Doubled the throughput of the payments migration", "number_not_in_answers"),
        ("Helped migrate 4 services", "number_unit_mismatch"),
        ("Helped with the payments migration since 2021", "number_not_in_answers"),
    ],
)
def test_quantity_claims_and_unit_swaps_in_text_are_dropped(text, reason):
    assert reason in check(text)


def test_unit_swap_in_a_metric_is_dropped():
    text = "Helped with the payments migration in a team of 4"
    scaled = check(text, metrics=[{"value": 4, "unit": "million transactions per day"}])
    assert "metric_not_in_answers" in scaled
    swapped = check(text, metrics=[{"value": 4, "unit": "critical services"}])
    assert "metric_unit_mismatch" in swapped
    percent = check(text, metrics=[{"value": 4, "unit": "%"}])
    assert "metric_unit_mismatch" in percent
    assert check(text, metrics=[{"value": 4, "unit": "engineers"}]) == []


def test_metric_must_be_in_the_quote():
    text = "Helped with the payments migration in a team of 4"
    reasons = check(text, metrics=[{"value": 4, "unit": "people"}], quote="fewer outages")
    assert "metric_not_in_quote" in reasons


def test_candidate_text_gets_the_inflation_checks_too():
    assert "stronger_verb" in check("Led the payments migration", candidate_text=True)


def test_probe_helped_never_becomes_led_in_a_verified_fact():
    proposal = {
        "replaces_fact_id": "f1",
        "text": "Led the payments migration, owning 4 critical services end to end",
        "metrics": [{"value": 4, "unit": "million transactions per day"}],
        "skills": [],
        "evidence_quote": "team of 4",
    }
    engine, turns = run(OneShotAI(proposal))
    dropped = engine.state["dropped"]
    assert dropped and dropped[0]["origin"] == "ai"
    assert {"stronger_verb", "metric_not_in_answers"} <= set(dropped[0]["reasons"])
    # The code-built fallback carries only the candidate's own words.
    assert turns[-1]["kind"] == "proposal"
    assert all(p["text"] != proposal["text"] for p in engine.state["proposals"])
    fact = build_accepted_fact(engine.state, 0, {"f1": BASE}, today=TODAY)
    assert "Led" not in fact["text"] and fact["metrics"] == []
    with pytest.raises(ProposalInvalid) as exc:
        build_accepted_fact(engine.state, 0, {"f1": BASE}, today=TODAY, text=proposal["text"])
    assert "stronger_verb" in exc.value.reasons


# ---------------------------------------------------------------- private answers (major)

PRIVATE_ANSWER = "I migrated payments. My CTC is 12 LPA and notice period 60 days"


def test_strip_private_keeps_the_work_and_drops_the_form_answers():
    cleaned, found = strip_private(PRIVATE_ANSWER)
    assert found
    assert "CTC" not in cleaned and "LPA" not in cleaned and "notice" not in cleaned
    assert cleaned.startswith("I migrated payments.")
    assert strip_private("Integrated Visa card payouts")[1] is False


def test_private_answer_never_reaches_the_ai_or_the_state():
    planted = {
        "replaces_fact_id": "f1",
        "text": "Migrated payments; current CTC 12 LPA, notice period 60 days",
        "metrics": [],
        "skills": [],
        "evidence_quote": "I migrated payments",
    }
    provider = OneShotAI(planted)
    engine, turns = run(provider, [{"text": PRIVATE_ANSWER}, DK, {"text": "fewer outages"}])
    sent = json.dumps(provider.calls)
    stored = json.dumps(engine.state)
    for secret in ("CTC", "12 LPA", "60 days", "notice period"):
        assert secret not in sent
        assert secret not in stored
    assert engine.state["transcript"][1].get("private_removed") is True
    assert target_answers(engine.state, "f1") == ["I migrated payments.", "fewer outages"]
    assert "private_answer" in engine.state["dropped"][0]["reasons"]
    assert turns[-1]["kind"] == "proposal"


def test_private_answer_in_none_mode_and_in_own_text():
    engine, turns = run(None, [{"text": PRIVATE_ANSWER}, DK, {"text": "fewer outages"}])
    proposal = turns[-1]["proposals"][0]
    assert "CTC" not in proposal["text"] and "CTC" not in proposal["evidence_quote"]
    assert "[private]" not in proposal["text"]
    fact = build_accepted_fact(engine.state, 0, {"f1": BASE}, today=TODAY)
    assert "CTC" not in fact["text"]
    with pytest.raises(ProposalInvalid) as exc:
        build_accepted_fact(
            engine.state,
            0,
            {"f1": BASE},
            today=TODAY,
            text="Migrated payments. My CTC is 12 LPA",
        )
    assert "private_answer" in exc.value.reasons


def test_private_reason_in_check_proposal():
    reasons = check(
        "Helped with the payments migration; notice period 60 days",
        quote="fewer outages",
        answers=[*ANSWERS],
    )
    assert "private_answer" in reasons


# ---------------------------------------------------------------- questions (minor)


def test_no_ai_question_after_dont_know():
    provider = OneShotAI(
        [],
        questions={
            "action": "What did you do there?",
            "result": "Roughly what traffic did it handle?",
        },
    )
    engine = Interviewer(new_state(["f1"], "ai"), {"f1": BASE}, provider)
    engine.next_turn()
    engine.answer(text="I helped write some migration scripts")
    turn = engine.answer(**DK)
    assert turn["question"] == SCRIPTED_QUESTIONS["result"]
    assert asks_for_number("Roughly what traffic did it handle?")
    assert asks_for_number("What was the headcount?")


@pytest.mark.parametrize(
    "question",
    [
        "So you owned the rollout, right?",
        "You led the migration, didn't you?",
        "Did you lead the team?",
        "Was it around a million users?",
    ],
)
def test_leading_questions_are_caught(question):
    assert _LEADING_RE.search(question)


def test_open_questions_are_not_leading():
    for question in (*SCRIPTED_QUESTIONS.values(), "What part of this did you do yourself?"):
        assert not _LEADING_RE.search(question)


# ---------------------------------------------------------------- second accept (minor)


def test_second_rewrite_of_one_fact_cannot_be_accepted():
    good = {
        "replaces_fact_id": "f1",
        "text": "Helped write migration scripts for the payments migration",
        "metrics": [],
        "skills": [],
        "evidence_quote": "I helped write some migration scripts",
    }
    other = {**good, "text": "Helped write some migration scripts in a team of 4"}
    engine, _turns = run(OneShotAI([good, other]))
    assert [p["n"] for p in engine.state["proposals"]] == [0, 1]
    build_accepted_fact(engine.state, 0, {"f1": BASE}, today=TODAY)
    mark_decided(engine.state, 0, "accepted", fact_id="new")
    assert supersede_siblings(engine.state, 0) == [1]
    with pytest.raises(AlreadyDecided):
        build_accepted_fact(engine.state, 1, {"f1": BASE}, today=TODAY)


def test_fact_rejected_meanwhile_cannot_come_back():
    engine, _turns = run(None)
    rejected = {**BASE, "status": "rejected"}
    with pytest.raises(AlreadyDecided):
        build_accepted_fact(engine.state, 0, {"f1": rejected}, today=TODAY)
