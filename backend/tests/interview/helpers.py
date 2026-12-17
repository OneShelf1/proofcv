"""Fictional fixture facts, scripted candidate replies and fake interview providers.

Every reply below is taken from (or close to) the fictional candidates' own brain dumps in
``fixtures/candidates/*/inputs/braindump.txt``. No real person's data is used, and no real AI
provider is ever called.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from app.config import REPO_ROOT
from app.domain import AIUnavailable, ContactInfo
from app.interview.engine import Interviewer, new_state

FIXTURES = REPO_ROOT / "fixtures" / "candidates"
SLUGS = ("dev4y_rahul", "fresher_ananya", "gcc_manager_meera")

DK = {"dont_know": True}
SKIP = {"skip": True}

AI_QUESTIONS = {
    "action": "What part of this did you do yourself?",
    "scale": "How big was it, in users, volume or team size?",
    "result": "What changed after your work?",
}


def ground_truth(slug: str) -> dict[str, Any]:
    return json.loads((FIXTURES / slug / "expected" / "ground_truth.json").read_text("utf-8"))


def fixture_facts(slug: str, status: str = "unverified") -> list[dict[str, Any]]:
    """The answer key's facts as fact dicts (as an importer would store them)."""
    facts = []
    for fact in ground_truth(slug)["facts"]:
        facts.append(
            {
                "id": fact["id"],
                "type": fact["type"],
                "text": fact["text"],
                "organization": fact.get("organization"),
                "title": fact.get("title"),
                "start_date": fact.get("start_date"),
                "end_date": fact.get("end_date"),
                "metrics": copy.deepcopy(fact.get("metrics") or []),
                "skills": list(fact.get("skills") or []),
                "source_quote": fact.get("source_quote"),
                "status": status,
                "visibility": "resume",
                "evidence": None,
            }
        )
    return facts


def fixture_contact(slug: str) -> ContactInfo:
    c = ground_truth(slug)["contact"]
    return ContactInfo(
        name=c["name"],
        email=c["email"],
        phone=c["phone"],
        city=c["city"],
        links=tuple(x for x in (c.get("linkedin"), c.get("github")) if x),
    )


def _p(text, quote, metrics=(), skills=()):
    return {"text": text, "evidence_quote": quote, "metrics": list(metrics), "skills": list(skills)}


# Per fixture: fact id -> replies per step (a string answer, DK or SKIP) and the honest
# proposal a well-behaved model would write from those replies (None when the fact is skipped).
SCRIPTS: dict[str, dict[str, dict[str, Any]]] = {
    "dev4y_rahul": {
        "dev4y_rahul-f08": {
            "replies": {
                "action": "First 6 months was mostly bug fixes and prod support tickets",
                "scale": DK,
                "result": "Manager wrote good handling of on-call incidents in my appraisal",
            },
            "proposal": _p(
                "Fixed bugs and handled production support tickets in the first 6 months",
                "First 6 months was mostly bug fixes and prod support tickets",
            ),
        },
        "dev4y_rahul-f38": {
            "replies": {
                "action": (
                    "i work on the payment status API and the webhook consumer that takes UPI "
                    "callbacks from our partner banks"
                ),
                "scale": DK,
                "result": "callbacks from partner banks update the payment status on their own",
            },
            "proposal": _p(
                "Works on the payment status API and the webhook consumer that takes UPI "
                "callbacks from partner banks",
                "the webhook consumer that takes UPI callbacks from our partner banks",
                skills=["UPI"],
            ),
        },
        "dev4y_rahul-f07": {
            "replies": {"action": SKIP},
            "proposal": None,
        },
        "dev4y_rahul-f39": {
            "replies": {
                "action": (
                    "i added a redis cache for the status lookups and found a missing index on "
                    "the txn_ref column"
                ),
                "scale": "p95 latency of the payment status API came down from 800ms to 300ms",
                "result": "this was early 2024, merchants stopped complaining about slow status",
            },
            "proposal": _p(
                "Added a Redis cache for payment status lookups and a missing index on the "
                "txn_ref column; p95 latency of the payment status API came down from 800ms "
                "to 300ms",
                "p95 latency of the payment status API came down from 800ms to 300ms",
                metrics=[{"value": 800, "unit": "ms"}, {"value": 300, "unit": "ms"}],
                skills=["Redis"],
            ),
        },
        "dev4y_rahul-f40": {
            "replies": {
                "action": (
                    "Arjun (my lead) led it and did the design, i wrote the bank settlement file "
                    "parsers for 3 banks and the mismatch report job"
                ),
                "scale": "3 banks so far",
                "result": "recon parsers shipped on time",
            },
            "proposal": _p(
                "Helped build the payout reconciliation service; wrote the bank settlement "
                "file parsers for 3 banks and the mismatch report job",
                "i wrote the bank settlement file parsers for 3 banks and the mismatch report job",
                metrics=[{"value": 3, "unit": "banks"}],
            ),
        },
        "dev4y_rahul-f41": {
            "replies": {
                "action": "i review PRs for 2 juniors",
                "scale": "on-call 1 week every month",
                "result": "good handling of on-call incidents, as per my manager",
            },
            "proposal": _p(
                "Reviews pull requests for 2 juniors and is on-call 1 week every month",
                "on-call 1 week every month",
                metrics=[{"value": 2, "unit": "juniors"}, {"value": 1, "unit": "week per month"}],
            ),
        },
    },
    "fresher_ananya": {
        "fresher_ananya-f23": {
            "replies": {
                "action": (
                    "I wrote a UPI collect-request status poller in Node.js using BullMQ queues"
                ),
                "scale": "in staging it was handling around 5k requests per day",
                "result": "merchants saw the payment status without refreshing",
            },
            "proposal": _p(
                "Wrote a UPI collect-request status poller in Node.js using BullMQ queues, "
                "handling around 5k requests per day in staging",
                "in staging it was handling around 5k requests per day",
                metrics=[{"value": 5000, "unit": "requests per day (staging)"}],
                skills=["Node.js", "BullMQ", "UPI"],
            ),
        },
        "fresher_ananya-f24": {
            "replies": {
                "action": "did some API testing in postman before every release",
                "scale": DK,
                "result": DK,
            },
            "proposal": _p(
                "Did API testing in Postman before every release",
                "API testing in postman before every release",
                skills=["Postman"],
            ),
        },
        "fresher_ananya-f37": {
            "replies": {
                "action": "I did the issue/return screens and the fine calculation in java swing",
                "scale": "SE mini project sem 4, java swing + mysql, nothing great tbh",
                "result": DK,
            },
            "proposal": _p(
                "Did the book issue/return screens and fine calculation in Java Swing with "
                "MySQL (semester 4 mini project)",
                "I did the issue/return screens and the fine calculation in java swing",
                skills=["Java Swing", "MySQL"],
            ),
        },
        "fresher_ananya-f31": {
            "replies": {
                "action": (
                    "I did the model part - transfer learning on MobileNetV2 in tensorflow, and "
                    "the flask API. android app was fully done by Rohan, i only tested it"
                ),
                "scale": "trained on ~10k leaf images",
                "result": "91% test accuracy",
            },
            "proposal": _p(
                "Built the leaf disease model (transfer learning on MobileNetV2 in TensorFlow, "
                "trained on ~10k leaf images, 91% test accuracy) and the Flask API; tested the "
                "Android app",
                "trained on ~10k leaf images",
                # 91% is in the text (the candidate said it) but not a metric: every metric
                # value must appear in the evidence quote.
                metrics=[{"value": 10000, "unit": "leaf images"}],
                skills=["TensorFlow", "MobileNetV2", "Flask"],
            ),
        },
        "fresher_ananya-f42": {
            "replies": {
                "action": "organised 'Code-Uncode' 24 hr hackathon",
                "scale": "approx 200 participants",
                "result": SKIP,
            },
            "proposal": None,  # skipped at the result step: no proposal
        },
    },
    "gcc_manager_meera": {
        "gcc_manager_meera-f42": {
            "replies": {
                "action": (
                    "as TL i did the release testing and the deployments for the renewal module"
                ),
                "scale": DK,
                "result": "nothing i can measure, releases just went smoother",
            },
            "proposal": _p(
                "Did the release testing and deployments for the renewal module",
                "i did the release testing and the deployments for the renewal module",
            ),
        },
        "gcc_manager_meera-f103": {
            "replies": {"action": SKIP},
            "proposal": None,
        },
        "gcc_manager_meera-f27": {
            "replies": {
                "action": "recon platform went live Mar 2023, I owned the delivery",
                "scale": "moved 23 nightly batch jobs from Autosys to AWS Step Functions",
                "result": (
                    "decommissioned the old recon servers -> infra cost saving approx "
                    "INR 2.4 crore per year (finance team number)"
                ),
            },
            "proposal": _p(
                "Delivered the payments reconciliation platform (live Mar 2023), moving 23 "
                "nightly batch jobs from Autosys to AWS Step Functions",
                "moved 23 nightly batch jobs from Autosys to AWS Step Functions",
                metrics=[{"value": 23, "unit": "nightly batch jobs"}],
                skills=["Autosys", "AWS Step Functions"],
            ),
        },
        "gcc_manager_meera-f28": {
            "replies": {
                "action": "handled multiple escalations from US business",
                "scale": DK,
                "result": "improved stakeholder mgmt with US partners",
            },
            "proposal": _p(
                "Handled escalations from the US business",
                "handled multiple escalations from US business",
            ),
        },
        "gcc_manager_meera-f29": {
            "replies": {
                "action": "hired 9 engineers in the year, screened approx 140 profiles",
                "scale": "took 60+ interviews myself",
                "result": DK,
            },
            "proposal": _p(
                "Hired 9 engineers in a year, screening approx 140 profiles and taking 60+ "
                "interviews",
                "hired 9 engineers in the year, screened approx 140 profiles",
                metrics=[
                    {"value": 9, "unit": "engineers hired"},
                    {"value": 140, "unit": "profiles screened"},
                ],
            ),
        },
    },
}


class ScriptedAI:
    """A fake AI provider: fixed open questions, then the given proposal per fact.

    ``proposals`` maps fact id -> proposal fields (or a list of them); ``overrides`` maps
    ``(fact_id, step)`` -> a raw turn to return instead (to plant bad questions/proposals).
    Every state it receives is kept in ``calls`` so tests can inspect what the AI saw.
    """

    name = "fake"

    def __init__(self, proposals=None, overrides=None):
        self.proposals = proposals or {}
        self.overrides = overrides or {}
        self.calls: list[dict[str, Any]] = []
        self.kwargs: list[dict[str, Any]] = []

    def interview_turn(self, state: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.calls.append(copy.deepcopy(state))
        self.kwargs.append(kwargs)
        fact_id = state["focus_fact_ids"][0]
        step = state["ask_about"]
        if (fact_id, step) in self.overrides:
            return copy.deepcopy(self.overrides[(fact_id, step)])
        if step == "propose":
            planned = self.proposals.get(fact_id)
            if planned is None:
                return {"kind": "done"}
            items = planned if isinstance(planned, list) else [planned]
            return {
                "kind": "proposal",
                "proposals": [{"replaces_fact_id": fact_id, **copy.deepcopy(p)} for p in items],
            }
        return {"kind": "question", "question": AI_QUESTIONS[step], "target_fact_id": fact_id}


class DownAI:
    """An AI provider that is configured but unreachable."""

    name = "claude"

    def __init__(self):
        self.calls = 0

    def interview_turn(self, state, **kwargs):
        self.calls += 1
        raise AIUnavailable("down")


def script_proposals(slug: str) -> dict[str, Any]:
    return {fid: s["proposal"] for fid, s in SCRIPTS[slug].items() if s["proposal"]}


def make_engine(
    facts: list[dict[str, Any]],
    target_ids: list[str],
    provider: Any,
    *,
    mode: str | None = None,
    contact: ContactInfo | None = None,
) -> Interviewer:
    by_id = {f["id"]: f for f in facts}
    if mode is None:
        mode = "scripted" if provider is None or getattr(provider, "name", "") == "none" else "ai"
    return Interviewer(
        new_state(target_ids, mode),
        {fid: by_id[fid] for fid in target_ids},
        provider,
        contact=contact,
        context_facts=[f for f in facts if f["type"] == "role"],
    )


def drive(engine: Interviewer, replies: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Run the interview to the end with scripted replies; returns every turn seen.

    ``replies[fact_id][step]`` is a string, DK or SKIP; a missing reply answers "I don't know".
    On a proposal turn the candidate moves on (skip).
    """
    turns = [engine.next_turn()]
    for _ in range(200):
        turn = turns[-1]
        if turn["kind"] == "done":
            return turns
        if turn["kind"] == "proposal":
            turns.append(engine.answer(skip=True))
            continue
        step = engine.state["cursor"]["step"]
        reply = replies.get(turn["target_fact_id"], {}).get(step, DK)
        if isinstance(reply, dict):
            turns.append(engine.answer(**reply))
        else:
            turns.append(engine.answer(text=reply))
    raise AssertionError("interview did not finish")


def all_answers(engine: Interviewer) -> str:
    return "\n".join(
        line["text"] for line in engine.state["transcript"] if line["role"] == "candidate"
    )
