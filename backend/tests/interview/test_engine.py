"""The interview state machine on the fictional fixtures, with fake providers only."""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.ai.none import NoneProvider
from app.ai.redact import REDACTED
from app.domain import AIOutputInvalid, ContactInfo
from app.interview.checks import numbers_in, stated_numbers
from app.interview.decisions import build_accepted_fact, mark_decided
from app.interview.engine import (
    NO_NUMBER_GUIDANCE,
    SCRIPTED_QUESTIONS,
    STEPS,
    asks_for_number,
    target_answers,
)
from app.interview.errors import (
    AlreadyDecided,
    InvalidAnswer,
    ProposalInvalid,
    ProposalNotFound,
    SessionFinished,
)
from app.interview.weakness import pick_weakest, weakness
from tests.interview.helpers import (
    AI_QUESTIONS,
    DK,
    SCRIPTS,
    SKIP,
    SLUGS,
    DownAI,
    ScriptedAI,
    all_answers,
    drive,
    fixture_contact,
    fixture_facts,
    make_engine,
    script_proposals,
)

TODAY = date(2026, 12, 17)


def _proposal_turns(turns):
    return [t for t in turns if t["kind"] == "proposal"]


def _replies(slug):
    return {fid: s["replies"] for fid, s in SCRIPTS[slug].items()}


# --------------------------------------------------------------------------- fixture runs


@pytest.mark.parametrize("slug", SLUGS)
def test_scripted_ai_run_on_each_fixture(slug):
    facts = fixture_facts(slug)
    contact = fixture_contact(slug)
    targets = [f["id"] for f in pick_weakest(facts)]
    provider = ScriptedAI(proposals=script_proposals(slug))
    engine = make_engine(facts, targets, provider, contact=contact)
    turns = drive(engine, _replies(slug))

    assert turns[-1]["kind"] == "done"
    assert engine.state["status"] == "done"
    # One question at a time, each about one of the targets, numbered 1..n.
    assert [t["turn_number"] for t in turns] == list(range(1, len(turns) + 1))
    for turn in turns:
        assert turn["progress"]["total"] == len(targets)
        if turn["kind"] == "question":
            assert turn["target_fact_id"] in targets
            assert "proposals" not in turn
            assert turn["target_fact"]["id"] == turn["target_fact_id"]

    expected = {fid for fid in targets if SCRIPTS[slug][fid]["proposal"]}
    proposed = {t["target_fact_id"] for t in _proposal_turns(turns)}
    assert proposed == expected
    assert engine.state["dropped"] == []

    # Skipped facts get no proposal and are recorded.
    skipped = [fid for fid in targets if SKIP in SCRIPTS[slug][fid]["replies"].values()]
    assert sorted(engine.state["skipped"]) == sorted(skipped)

    # Every proposal is built only from the candidate's words.
    for proposal in engine.state["proposals"]:
        answers = target_answers(engine.state, proposal["target_fact_id"])
        assert any(proposal["evidence_quote"] in a for a in answers)
        said = set().union(*(numbers_in(a) for a in answers))
        assert stated_numbers(proposal["text"]) <= said | numbers_in(
            next(f for f in facts if f["id"] == proposal["target_fact_id"])["text"]
        )

    # Contact details never reached the provider, and the AI saw one fact's transcript at a time.
    sent = json.dumps(provider.calls)
    for value in (contact.name, contact.email, contact.phone):
        assert value not in sent
    for call in provider.calls:
        assert len(call["focus_fact_ids"]) == 1
        assert call["ask_about"] in (*STEPS, "propose")


@pytest.mark.parametrize("slug", SLUGS)
def test_accepting_every_fixture_proposal_gives_verified_interview_facts(slug):
    facts = fixture_facts(slug)
    targets = [f["id"] for f in pick_weakest(facts)]
    engine = make_engine(facts, targets, ScriptedAI(proposals=script_proposals(slug)))
    drive(engine, _replies(slug))
    by_id = {f["id"]: f for f in facts}
    for proposal in list(engine.state["proposals"]):
        new = build_accepted_fact(engine.state, proposal["n"], by_id, today=TODAY)
        old = by_id[proposal["target_fact_id"]]
        assert new["status"] == "verified"
        assert new["evidence"] == (
            f'stated in interview on 2026-12-17: "{proposal["evidence_quote"]}"'
        )
        assert new["source_quote"] == proposal["evidence_quote"]
        for key in ("type", "organization", "title", "start_date", "end_date"):
            assert new[key] == old[key]
        mark_decided(engine.state, proposal["n"], "accepted", fact_id="new-id")
    with pytest.raises(AlreadyDecided):
        build_accepted_fact(engine.state, 0, by_id, today=TODAY)


# --------------------------------------------------------------------------- invented numbers


def test_fake_provider_number_never_typed_is_caught():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f40"
    lie = {
        "text": "Led the payout reconciliation service, matching 50,000 payouts a day",
        "metrics": [{"value": 50000, "unit": "payouts per day"}],
        "skills": [],
        "evidence_quote": "i wrote the bank settlement file parsers for 3 banks",
    }
    engine = make_engine(facts, [fid], ScriptedAI(proposals={fid: lie}))
    turns = drive(engine, {fid: SCRIPTS["dev4y_rahul"][fid]["replies"]})

    assert engine.state["dropped"][0]["origin"] == "ai"
    reasons = engine.state["dropped"][0]["reasons"]
    assert "metric_not_in_answers" in reasons
    assert "number_not_in_answers" in reasons
    # The lie never reaches the candidate; the code-built proposal (their own words) does.
    proposals = engine.state["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["origin"] == "scripted"
    assert "50,000" not in json.dumps(_proposal_turns(turns))
    assert _proposal_turns(turns)[0]["write_own_text"] is True


@pytest.mark.parametrize(
    ("lie", "reason"),
    [
        (
            {"text": "Wrote parsers for 3 banks using Kafka", "skills": ["Kafka"]},
            "skill_not_in_answers",
        ),
        ({"text": "Wrote parsers for 3 banks at Nimbus Payments"}, "name_not_in_answers"),
        ({"evidence_quote": "I designed the whole service"}, "evidence_quote_not_in_answers"),
        ({"text": "Wrote parsers for 3 banks, cutting mismatches by 35%"}, "number_not_in_answers"),
    ],
)
def test_other_invented_details_are_dropped(lie, reason):
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f40"
    honest = SCRIPTS["dev4y_rahul"][fid]["proposal"]
    planted = {**honest, **lie}
    engine = make_engine(facts, [fid], ScriptedAI(proposals={fid: [planted, honest]}))
    drive(engine, {fid: SCRIPTS["dev4y_rahul"][fid]["replies"]})
    assert reason in engine.state["dropped"][0]["reasons"]
    # The honest proposal in the same turn survives on its own.
    assert [p["text"] for p in engine.state["proposals"]] == [honest["text"]]


def test_number_suggested_in_a_question_is_replaced_by_a_fixed_question():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f38"
    leading = {"kind": "question", "question": "Was it around 50,000 a day?", "target_fact_id": fid}
    other = {
        "kind": "question",
        "question": "Did you lead the payments team?",
        "target_fact_id": fid,
    }
    provider = ScriptedAI(overrides={(fid, "scale"): leading, (fid, "result"): other})
    engine = make_engine(facts, [fid], provider)
    turns = drive(engine, {fid: {"action": "i work on the payment status API"}})
    questions = [t["question"] for t in turns if t["kind"] == "question"]
    assert questions[1] == SCRIPTED_QUESTIONS["scale"]
    assert questions[2] == SCRIPTED_QUESTIONS["result"]
    assert not any("50,000" in q or "lead" in q for q in questions)


# --------------------------------------------------------------------------- I don't know


def test_dont_know_is_never_asked_again_and_the_bullet_has_no_number():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f38"
    asks_again = {
        "kind": "question",
        "question": "Roughly how many callbacks a day does the consumer take?",
        "target_fact_id": fid,
    }
    provider = ScriptedAI(
        proposals={fid: SCRIPTS["dev4y_rahul"][fid]["proposal"]},
        overrides={(fid, "result"): asks_again},
    )
    engine = make_engine(facts, [fid], provider)
    turns = drive(engine, {fid: SCRIPTS["dev4y_rahul"][fid]["replies"]})

    assert engine.state["dont_know"] == {fid: ["scale"]}
    questions = [t["question"] for t in turns if t["kind"] == "question"]
    after = questions[questions.index(AI_QUESTIONS["scale"]) + 1 :]
    assert after and not any(asks_for_number(q) for q in after)
    # The AI was told not to ask for or write a number for this fact.
    later_calls = [c for c in provider.calls if c["ask_about"] in {"result", "propose"}]
    assert all(c["dont_know_steps"] == ["scale"] for c in later_calls)
    assert all(NO_NUMBER_GUIDANCE in c["guidance"] for c in later_calls)

    by_id = {f["id"]: f for f in facts}
    new = build_accepted_fact(engine.state, 0, by_id, today=TODAY)
    assert new["metrics"] == []
    assert not any(ch.isdigit() for ch in new["text"])


def test_dont_know_blocks_a_guessed_number_from_the_ai():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f38"
    guess = {
        "text": "Works on the payment status API handling about 10,000 UPI callbacks a day",
        "metrics": [{"value": 10000, "unit": "callbacks per day"}],
        "skills": ["UPI"],
        "evidence_quote": "the webhook consumer that takes UPI callbacks from our partner banks",
    }
    engine = make_engine(facts, [fid], ScriptedAI(proposals={fid: guess}))
    drive(engine, {fid: SCRIPTS["dev4y_rahul"][fid]["replies"]})
    assert engine.state["dropped"][0]["reasons"][:2] == [
        "metric_not_in_answers",
        "number_not_in_answers",
    ]
    for proposal in engine.state["proposals"]:
        assert proposal["metrics"] == []
        assert "10,000" not in proposal["text"]


def test_metric_the_candidate_typed_elsewhere_is_still_blocked_after_dont_know():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f40"
    proposal = SCRIPTS["dev4y_rahul"][fid]["proposal"]  # has metric 3 banks
    engine = make_engine(facts, [fid], ScriptedAI(proposals={fid: proposal}))
    replies = {**SCRIPTS["dev4y_rahul"][fid]["replies"], "scale": DK}
    drive(engine, {fid: replies})
    assert "metric_after_dont_know" in engine.state["dropped"][0]["reasons"]


def test_only_dont_know_answers_leave_the_fact_untouched():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f38"
    engine = make_engine(
        facts, [fid], ScriptedAI(proposals={fid: SCRIPTS["dev4y_rahul"][fid]["proposal"]})
    )
    turns = drive(engine, {fid: {"action": DK, "scale": DK, "result": DK}})
    assert [t["kind"] for t in turns] == ["question", "question", "question", "done"]
    assert engine.state["proposals"] == []


# --------------------------------------------------------------------------- AI_PROVIDER=none


def test_none_mode_asks_fixed_questions_and_the_candidate_writes_the_bullet():
    facts = fixture_facts("fresher_ananya")
    fid = "fresher_ananya-f23"
    replies = SCRIPTS["fresher_ananya"][fid]["replies"]
    engine = make_engine(facts, [fid], NoneProvider())
    assert engine.state["mode"] == "scripted"
    turns = drive(engine, {fid: replies})

    questions = [t["question"] for t in turns if t["kind"] == "question"]
    assert questions == [SCRIPTED_QUESTIONS[s] for s in STEPS]
    assert questions == [
        "What did you personally do?",
        "How big was it: users, volume, team size, money?",
        "What changed because of it?",
    ]
    (turn,) = _proposal_turns(turns)
    assert turn["write_own_text"] is True and turn["note"]
    (proposal,) = turn["proposals"]
    assert proposal["evidence_quote"] == " / ".join(replies[s] for s in STEPS)
    assert proposal["metrics"] == [] and proposal["skills"] == []
    assert set(proposal) == {
        "n",
        "status",
        "replaces_fact_id",
        "text",
        "metrics",
        "skills",
        "evidence_quote",
    }

    by_id = {f["id"]: f for f in facts}
    own = "Wrote a UPI collect-request status poller in Node.js with BullMQ (around 5k/day)"
    new = build_accepted_fact(engine.state, 0, by_id, today=TODAY, text=own)
    assert new["text"] == own
    assert new["status"] == "verified"
    assert {"Node.js", "BullMQ"} <= set(new["skills"])
    assert new["evidence"].startswith('stated in interview on 2026-12-17: "I wrote a UPI')

    # Without own text, the candidate's answers themselves are the bullet.
    plain = build_accepted_fact(engine.state, 0, by_id, today=TODAY)
    assert plain["text"].startswith("I wrote a UPI collect-request status poller")


@pytest.mark.parametrize(
    ("own", "reason"),
    [
        ("Wrote a status poller handling 50k requests per day", "number_not_in_answers"),
        ("Wrote a status poller in Go with Kafka", "skill_not_in_answers"),
        ("Wrote a status poller; mail ananya.kulkarni@example.com", "contact_data"),
        ("   ", "empty_text"),
    ],
)
def test_none_mode_own_text_gets_the_same_checks(own, reason):
    facts = fixture_facts("fresher_ananya")
    fid = "fresher_ananya-f23"
    contact = fixture_contact("fresher_ananya")
    engine = make_engine(facts, [fid], NoneProvider(), contact=contact)
    drive(engine, {fid: SCRIPTS["fresher_ananya"][fid]["replies"]})
    with pytest.raises(ProposalInvalid) as exc:
        build_accepted_fact(
            engine.state, 0, {f["id"]: f for f in facts}, today=TODAY, text=own, contact=contact
        )
    assert reason in exc.value.reasons


@pytest.mark.parametrize("provider", [DownAI(), None])
def test_unavailable_ai_falls_back_to_fixed_questions(provider):
    facts = fixture_facts("gcc_manager_meera")
    fid = "gcc_manager_meera-f27"
    engine = make_engine(facts, [fid], provider, mode="ai")
    turns = drive(engine, {fid: SCRIPTS["gcc_manager_meera"][fid]["replies"]})
    assert [t["question"] for t in turns if t["kind"] == "question"] == [
        SCRIPTED_QUESTIONS[s] for s in STEPS
    ]
    assert _proposal_turns(turns)[0]["write_own_text"] is True


def test_invalid_ai_output_falls_back_too():
    class Broken(ScriptedAI):
        def interview_turn(self, state, **kwargs):
            raise AIOutputInvalid("twice invalid")

    facts = fixture_facts("gcc_manager_meera")
    fid = "gcc_manager_meera-f29"
    engine = make_engine(facts, [fid], Broken())
    turns = drive(engine, {fid: SCRIPTS["gcc_manager_meera"][fid]["replies"]})
    assert turns[0]["question"] == SCRIPTED_QUESTIONS["action"]
    assert _proposal_turns(turns)


# --------------------------------------------------------------------------- 5 vague bullets


def test_five_vague_bullets_become_specific_accepted_facts():
    slug = "dev4y_rahul"
    facts = fixture_facts(slug)
    targets = [
        "dev4y_rahul-f08",
        "dev4y_rahul-f38",
        "dev4y_rahul-f39",
        "dev4y_rahul-f40",
        "dev4y_rahul-f41",
    ]
    by_id = {f["id"]: f for f in facts}
    assert all(weakness(by_id[t])[0] > 0 for t in targets)
    engine = make_engine(facts, targets, ScriptedAI(proposals=script_proposals(slug)))
    turns = drive(engine, _replies(slug))
    assert len(_proposal_turns(turns)) == 5

    accepted = []
    for proposal in list(engine.state["proposals"]):
        new = build_accepted_fact(engine.state, proposal["n"], by_id, today=TODAY)
        mark_decided(engine.state, proposal["n"], "accepted", fact_id=f"new-{proposal['n']}")
        accepted.append((by_id[proposal["target_fact_id"]], new))

    assert len(accepted) == 5
    for old, new in accepted:
        assert new["status"] == "verified"
        assert new["text"] != old["text"]
        assert new["replaces_fact_id"] == old["id"]
        # More specific: a number or a named tool now, and a weaker weakness score.
        assert new["metrics"] or new["skills"] or any(ch.isdigit() for ch in new["text"])
        assert weakness(new)[0] < weakness(old)[0]
        # Nothing the candidate did not say.
        said = numbers_in(all_answers(engine)) | numbers_in(old["text"])
        assert {float(m["value"]) for m in new["metrics"]} <= said
    assert all(p["status"] == "accepted" for p in engine.state["proposals"])


# --------------------------------------------------------------------------- answers and state


def test_answer_must_be_exactly_one_kind():
    facts = fixture_facts("dev4y_rahul")
    engine = make_engine(facts, ["dev4y_rahul-f38"], NoneProvider())
    engine.next_turn()
    for bad in ({}, {"text": "x", "skip": True}, {"dont_know": True, "skip": True}):
        with pytest.raises(InvalidAnswer):
            engine.answer(**bad)
    with pytest.raises(InvalidAnswer):
        engine.answer(text="   ")
    with pytest.raises(InvalidAnswer):
        engine.answer(text="x" * 5001)


def test_finished_session_refuses_answers():
    facts = fixture_facts("dev4y_rahul")
    engine = make_engine(facts, ["dev4y_rahul-f38"], NoneProvider())
    engine.next_turn()
    turn = engine.answer(skip=True)
    assert turn["kind"] == "done"
    assert turn["target_fact"] is None
    with pytest.raises(SessionFinished):
        engine.answer(text="more")


def test_no_targets_means_done_at_once():
    engine = make_engine([], [], NoneProvider())
    turn = engine.next_turn()
    assert turn == {
        "turn_number": 1,
        "kind": "done",
        "target_fact": None,
        "progress": {"index": 0, "total": 0},
    }


def test_answers_are_redacted_before_storage_and_before_the_ai():
    slug = "dev4y_rahul"
    facts = fixture_facts(slug)
    contact = fixture_contact(slug)
    fid = "dev4y_rahul-f40"
    provider = ScriptedAI(proposals=script_proposals(slug))
    engine = make_engine(facts, [fid], provider, contact=contact)
    leaky = {
        "action": "Rahul Menon here, call +91 90000 00012 or rahul.menon@example.com",
        "scale": "3 banks so far",
        "result": "see https://github.com/rahulmenon-fixture for the parsers",
    }
    drive(engine, {fid: leaky})
    stored = json.dumps(engine.state)
    sent = json.dumps(provider.calls)
    for value in ("Rahul Menon", "90000 00012", "rahul.menon@example.com", "rahulmenon-fixture"):
        assert value not in stored
        assert value not in sent
    assert REDACTED in stored


def test_reject_and_unknown_proposals():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f39"
    engine = make_engine(
        facts, [fid], ScriptedAI(proposals={fid: SCRIPTS["dev4y_rahul"][fid]["proposal"]})
    )
    drive(engine, {fid: SCRIPTS["dev4y_rahul"][fid]["replies"]})
    view = mark_decided(engine.state, 0, "rejected")
    assert view["status"] == "rejected"
    assert engine.state["turns"][-2]["proposals"][0]["status"] == "rejected"
    with pytest.raises(AlreadyDecided):
        mark_decided(engine.state, 0, "accepted")
    with pytest.raises(ProposalNotFound):
        mark_decided(engine.state, 7, "rejected")


def test_proposal_turn_then_continue_records_nothing():
    facts = fixture_facts("dev4y_rahul")
    fid = "dev4y_rahul-f39"
    engine = make_engine(facts, [fid, "dev4y_rahul-f40"], NoneProvider())
    replies = SCRIPTS["dev4y_rahul"][fid]["replies"]
    turn = engine.next_turn()
    for step in STEPS:
        turn = engine.answer(text=replies[step])
    assert turn["kind"] == "proposal"
    before = len(engine.state["answers"])
    turn = engine.answer(text="ignored on a proposal turn")
    assert turn["kind"] == "question"
    assert turn["target_fact_id"] == "dev4y_rahul-f40"
    assert turn["progress"] == {"index": 2, "total": 2}
    assert len(engine.state["answers"]) == before
    assert "ignored" not in json.dumps(engine.state)


def test_rejected_target_is_skipped():
    facts = fixture_facts("dev4y_rahul")
    for fact in facts:
        if fact["id"] == "dev4y_rahul-f38":
            fact["status"] = "rejected"
    engine = make_engine(facts, ["dev4y_rahul-f38", "dev4y_rahul-f39"], NoneProvider())
    assert engine.next_turn()["target_fact_id"] == "dev4y_rahul-f39"


def test_contact_value_in_fact_text_is_redacted_for_the_ai():
    contact = ContactInfo(name="Rahul Menon", email="rahul.menon@example.com")
    facts = [
        {
            "id": "x1",
            "type": "bullet",
            "text": "Worked on payments with Rahul Menon's team",
            "status": "unverified",
            "skills": [],
            "metrics": [],
        },
    ]
    provider = ScriptedAI()
    engine = make_engine(facts, ["x1"], provider, contact=contact)
    engine.next_turn()
    assert "Rahul Menon" not in json.dumps(provider.calls)
