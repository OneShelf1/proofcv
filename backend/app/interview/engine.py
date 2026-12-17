"""The interview state machine. Pure: no database, so it can be tested on fixture facts.

For each target fact, code walks three steps, one question at a time:

1. ``action``: what the candidate personally did;
2. ``scale``: how big it was (users, volume, team size, money);
3. ``result``: what changed because of it;

then ``propose``: a rewritten fact built only from the candidate's answers. In AI mode the
provider (``provider.interview_turn(state)``, the AI layer's interface) words each question and
the proposal; code checks everything it returns and falls back to its own fixed questions
when the provider is unavailable or returns something unusable. With ``AI_PROVIDER=none`` the
questions are the fixed ones and the proposal carries the candidate's own answers as evidence
and asks them to write the new bullet text themselves.

The candidate may answer, say "I don't know" (that step is never asked again and, for the
scale step, the bullet gets no new number) or skip (the fact is left as it is).

``state`` is plain JSON and holds no contact data: every answer is redacted before it is
stored, and every question/proposal from the provider is checked for contact data. Private
form answers (CTC, notice period, relocation, work authorisation) are cut out of every answer
too, before it is stored or sent to the AI: they are never resume facts.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any

from app.ai.redact import (
    REDACTED,
    ContactDataLeak,
    assert_no_contact_data,
    find_contact_data,
    redact_contacts,
)
from app.domain import AIOutputInvalid, AIUnavailable, ContactInfo
from app.importers.private import PRIVATE_MARK, is_private_fact
from app.interview.checks import (
    QUOTE_JOIN,
    check_proposal,
    fact_numbers,
    numbers_in,
)
from app.interview.errors import InvalidAnswer, SessionFinished

logger = logging.getLogger("proofcv.interview")

STATE_VERSION = 1
STEPS = ("action", "scale", "result")
PROPOSE = "propose"
SCRIPTED_QUESTIONS = {
    "action": "What did you personally do?",
    "scale": "How big was it: users, volume, team size, money?",
    "result": "What changed because of it?",
}
# What the AI is asked to cover at each step (passed through as context to interview_turn).
STEP_GUIDANCE = {
    "action": "Ask one open question about what the candidate personally did on this fact.",
    "scale": (
        "Ask one open question about how big it was (users, volume, team size, money). "
        "Do not suggest any number or range."
    ),
    "result": "Ask one open question about what changed because of it.",
    PROPOSE: (
        "Return a proposal turn now: rewrite the focus fact using only the candidate's own "
        "answers in the transcript. evidence_quote must be copied exactly from one answer."
    ),
}
NO_NUMBER_GUIDANCE = (
    "The candidate does not know the number for this fact. Do not ask for any number again "
    "and write the proposal without a number."
)
WRITE_OWN_TEXT_NOTE = (
    "Write the new bullet in your own words, using only what you said above. "
    "No number or tool you did not mention."
)
DONT_KNOW_TEXT = "I don't know."
SKIP_TEXT = "Skip this fact."
MAX_QUESTIONS_PER_TARGET = 4
MAX_ANSWER_CHARS = 5000
MAX_QUESTION_CHARS = 500

# Questions that ask for a number: never asked again once the candidate said "I don't know".
# (Belt and braces: after "I don't know" on scale or result, AI-worded questions are not used
# at all for that fact; this list also guards the follow-up questions.)
_ASKS_NUMBER_RE = re.compile(
    r"\b(how (many|much|big|large|long|often|fast|quickly|frequently|far|high|low)|"
    r"number of|numbers?|percent(age)?|metrics?|size|sized|volume|count|scale|users?|"
    r"revenue|money|budget|cost|savings?|latency|throughput|traffic|load|headcount|"
    r"head count|requests?|transactions?|orders?|customers?|people|team|lakhs?|crores?|"
    r"thousands?|millions?|figures?|quantify|estimate|ballpark|roughly|approximately|"
    r"by how|what was the (size|volume|scale|reach|impact))\b|%",
    re.IGNORECASE,
)
# Leading wording the interviewer must not use (it plants a claim for the candidate to agree to).
_LEADING_RE = re.compile(
    r"\b(did you (lead|own|manage|architect|design|drive|head|spearhead|build|create)|"
    r"were you the (lead|owner|manager|architect|head)|"
    r"(was|is) it (around|about|roughly|over|more than|at least|nearly|close to)|"
    r"so you (led|owned|managed|architected|designed|drove|built|ran|headed|spearheaded)|"
    r"you (led|owned|managed|architected|drove|headed|spearheaded)\b[^?]*\?)|"
    r",\s*(right|correct|yes|no|isn'?t it|wasn'?t it|didn'?t you|weren'?t you)\s*\?",
    re.IGNORECASE,
)
# Where an answer is cut into pieces to find private form answers: sentences, clauses, "and".
_PIECE_SPLIT_RE = re.compile(r"((?<=[.!?;])\s+|\n+|,\s+|\s+(?:and|but|also)\s+)", re.IGNORECASE)
# Fact fields shown to the AI (the AI layer projects again; never evidence or contact data).
_AI_FACT_FIELDS = (
    "id",
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
    "status",
)


def new_state(target_ids: list[str], mode: str) -> dict[str, Any]:
    """A fresh session state. ``mode`` is ``ai`` or ``scripted``."""
    if mode not in {"ai", "scripted"}:
        raise ValueError("mode must be 'ai' or 'scripted'")
    return {
        "v": STATE_VERSION,
        "mode": mode,
        "status": "active",
        "targets": [str(t) for t in target_ids],
        "cursor": {"target": 0, "step": STEPS[0], "asked": 0, "awaiting": None},
        "dont_know": {},
        "skipped": [],
        # AI-layer layout: [{role, text, target_fact_id, step, dont_know?, skip?}]
        "transcript": [],
        # Contract layout (InterviewTurn / InterviewAnswer), for the raw export.
        "turns": [],
        "answers": [],
        "proposals": [],
        # Proposals code dropped: {target_fact_id, origin, reasons} (codes only, no text).
        "dropped": [],
    }


def is_scripted_provider(provider: Any) -> bool:
    return provider is None or getattr(provider, "name", None) == "none"


def clean_text(text: str, contact: ContactInfo | None) -> str:
    """``text`` with contact data redacted; the whole text is replaced if any remains."""
    cleaned = redact_contacts(text, contact)
    try:
        assert_no_contact_data(cleaned, contact)
    except ContactDataLeak:
        return REDACTED
    return cleaned


def strip_private(text: str) -> tuple[str, bool]:
    """``text`` with every sentence or clause that states a private form answer (CTC, notice
    period, relocation, work authorisation) replaced by ``[private]``; and whether any was."""
    parts = _PIECE_SPLIT_RE.split(text)
    found = False
    for i in range(0, len(parts), 2):
        if parts[i].strip() and is_private_fact({"text": parts[i]}):
            parts[i] = PRIVATE_MARK
            found = True
    if not found:
        return text, False
    # One marker for a run of private pieces ("[private] and [private]" -> "[private]").
    out: list[str] = [parts[0]]
    for i in range(1, len(parts) - 1, 2):
        if out[-1] == PRIVATE_MARK and parts[i + 1] == PRIVATE_MARK:
            continue
        out += [parts[i], parts[i + 1]]
    return "".join(out), True


def answer_pieces(text: str) -> list[str]:
    """The usable parts of a stored answer: exact spans of it, without ``[private]`` markers."""
    pieces = []
    for piece in text.split(PRIVATE_MARK):
        piece = piece.strip(" \t\n,;")
        for word in ("and ", "but ", "also "):
            if piece.lower().startswith(word):
                piece = piece[len(word) :]
        if len(piece.strip()) >= 3 and piece.strip().lower() not in {"and", "but", "also"}:
            pieces.append(piece.strip())
    return pieces


def asks_for_number(question: str) -> bool:
    return bool(_ASKS_NUMBER_RE.search(question or ""))


def proposal_view(proposal: dict[str, Any]) -> dict[str, Any]:
    """The contract's ``InterviewProposal`` (no internal bookkeeping keys)."""
    return {
        "n": proposal["n"],
        "status": proposal["status"],
        "replaces_fact_id": proposal["replaces_fact_id"],
        "text": proposal["text"],
        "metrics": copy.deepcopy(proposal["metrics"]),
        "skills": list(proposal["skills"]),
        "evidence_quote": proposal["evidence_quote"],
    }


def target_answers(state: dict[str, Any], fact_id: str) -> list[str]:
    """The candidate's own text answers about ``fact_id`` (no "I don't know" or skip lines).

    An answer with a private form answer cut out counts as its remaining pieces, each an exact
    span of the stored answer.
    """
    out: list[str] = []
    for line in state["transcript"]:
        if (
            line.get("role") == "candidate"
            and line.get("target_fact_id") == fact_id
            and not line.get("dont_know")
            and not line.get("skip")
            and line.get("text")
            and line["text"] != REDACTED
        ):
            out.extend(answer_pieces(line["text"]))
    return out


class Interviewer:
    """Drives one session's ``state``. Mutates ``self.state`` in place.

    ``facts_by_id`` holds the target facts (and may hold more); ``context_facts`` are extra
    facts shown to the AI for context (e.g. the roles at the same organisations).
    ``provider_kwargs`` are passed to ``provider.interview_turn`` (contact/session/user_id).
    """

    def __init__(
        self,
        state: dict[str, Any],
        facts_by_id: dict[str, dict[str, Any]],
        provider: Any,
        *,
        contact: ContactInfo | None = None,
        context_facts: list[dict[str, Any]] | None = None,
        provider_kwargs: dict[str, Any] | None = None,
    ):
        self.state = state
        self.facts = {str(k): v for k, v in facts_by_id.items()}
        self.provider = provider
        self.contact = contact
        self.context_facts = list(context_facts or [])
        self.provider_kwargs = dict(provider_kwargs or {})

    # ------------------------------------------------------------------ public

    @property
    def done(self) -> bool:
        return self.state["status"] == "done"

    def current_turn(self) -> dict[str, Any] | None:
        """The last turn emitted (contract part plus target_fact/progress), or None."""
        if not self.state["turns"]:
            return None
        turn = copy.deepcopy(self.state["turns"][-1])
        return self._decorate(turn)

    def next_turn(self) -> dict[str, Any]:
        """Produce the next turn from the cursor. Call once at start; answer() calls it after."""
        if self.done:
            raise SessionFinished("This interview is finished; start a new one.")
        while True:
            cursor = self.state["cursor"]
            targets = self.state["targets"]
            if cursor["target"] >= len(targets):
                return self._finish()
            fact_id = targets[cursor["target"]]
            fact = self.facts.get(fact_id)
            if fact is None or fact.get("status") == "rejected":
                self._next_target()  # deleted or rejected meanwhile: nothing to ask
                continue
            if cursor["step"] in STEPS:
                turn = self._ask(fact_id, fact)
            else:
                turn = self._propose(fact_id, fact)
            if turn is not None:
                return turn

    def answer(
        self, *, text: str | None = None, dont_know: bool = False, skip: bool = False
    ) -> dict[str, Any]:
        """Record the candidate's reply to the current question and return the next turn.

        On a proposal turn there is no question: any reply just moves on (nothing is stored).
        """
        given = [text is not None, bool(dont_know), bool(skip)]
        if sum(given) != 1:
            raise InvalidAnswer("Send exactly one of text, dont_know or skip.")
        if text is not None:
            if not isinstance(text, str) or not text.strip():
                raise InvalidAnswer("The answer text is empty.")
            if len(text) > MAX_ANSWER_CHARS:
                raise InvalidAnswer(f"The answer is longer than {MAX_ANSWER_CHARS} characters.")
        if self.done:
            raise SessionFinished("This interview is finished; start a new one.")
        cursor = self.state["cursor"]
        if cursor["awaiting"] != "answer":
            cursor["awaiting"] = None
            return self.next_turn()

        fact_id = self.state["targets"][cursor["target"]]
        step = cursor["step"]
        line: dict[str, Any] = {"role": "candidate", "target_fact_id": fact_id, "step": step}
        if skip:
            line.update(text=SKIP_TEXT, skip=True)
            self.state["answers"].append({"skip": True})
            if fact_id not in self.state["skipped"]:
                self.state["skipped"].append(fact_id)
            self.state["transcript"].append(line)
            self._next_target()
            return self.next_turn()
        if dont_know:
            line.update(text=DONT_KNOW_TEXT, dont_know=True)
            self.state["answers"].append({"dont_know": True})
            steps = self.state["dont_know"].setdefault(fact_id, [])
            if step not in steps:
                steps.append(step)
        else:
            cleaned = clean_text(text.strip(), self.contact)
            cleaned, private = strip_private(cleaned)
            if private:
                # Kept out of the transcript, the AI call and every proposal; logged by kind only.
                line["private_removed"] = True
                logger.info("interview answer: private form answer removed")
            line["text"] = cleaned
            self.state["answers"].append({"text": cleaned})
        self.state["transcript"].append(line)
        cursor["awaiting"] = None
        if step in STEPS:
            index = STEPS.index(step)
            cursor["step"] = STEPS[index + 1] if index + 1 < len(STEPS) else PROPOSE
        return self.next_turn()

    # ------------------------------------------------------------------ steps

    def _ask(self, fact_id: str, fact: dict[str, Any]) -> dict[str, Any] | None:
        cursor = self.state["cursor"]
        step = cursor["step"]
        if self._ai_mode() and not self._said_dont_know(fact_id):
            result = self._call_ai(fact_id, step)
            if result is not None:
                kind = result.get("kind")
                if kind == "question":
                    question = self._valid_question(result, fact_id, fact)
                    if question is not None:
                        return self._emit_question(fact_id, step, question)
                elif kind == "proposal":
                    kept = self._keep_ai_proposals(result, fact_id, fact)
                    if kept:
                        return self._emit_proposals(fact_id, kept)
                elif kind == "done":
                    # The AI has nothing more to ask about this fact.
                    cursor["step"] = PROPOSE
                    cursor["ai_done"] = True
                    return None
        return self._emit_question(fact_id, step, SCRIPTED_QUESTIONS[step])

    def _propose(self, fact_id: str, fact: dict[str, Any]) -> dict[str, Any] | None:
        cursor = self.state["cursor"]
        answers = target_answers(self.state, fact_id)
        if not answers:
            self._next_target()  # only "I don't know": keep the fact as it is
            return None
        if self._ai_mode() and not cursor.get("ai_done"):
            result = self._call_ai(fact_id, PROPOSE)
            if result is not None:
                kind = result.get("kind")
                if kind == "proposal":
                    kept = self._keep_ai_proposals(result, fact_id, fact)
                    if kept:
                        return self._emit_proposals(fact_id, kept)
                elif kind == "question" and cursor["asked"] < MAX_QUESTIONS_PER_TARGET:
                    question = self._valid_question(result, fact_id, fact)
                    if question is not None:
                        return self._emit_question(fact_id, PROPOSE, question)
        return self._scripted_proposal(fact_id, fact, answers)

    def _scripted_proposal(
        self, fact_id: str, fact: dict[str, Any], answers: list[str]
    ) -> dict[str, Any] | None:
        """The candidate's own words as evidence; they write (or keep) the new bullet text."""
        draft = {
            "replaces_fact_id": fact_id,
            "text": " ".join(_as_sentence(a) for a in answers),
            "metrics": [],
            "skills": [],
            "evidence_quote": QUOTE_JOIN.join(answers),
        }
        reasons = check_proposal(
            draft,
            answers=answers,
            base_fact=fact,
            target_fact_id=fact_id,
            dont_know_steps=self.state["dont_know"].get(fact_id, []),
            contact=self.contact,
            candidate_text=True,
            allow_joined_quote=True,
        )
        if reasons:
            self._drop(fact_id, "scripted", reasons)
            self._next_target()
            return None
        return self._emit_proposals(fact_id, [draft], origin="scripted")

    # ------------------------------------------------------------------ AI

    def _said_dont_know(self, fact_id: str) -> bool:
        """The candidate said "I don't know" to the scale or result question for this fact.

        From then on only the fixed questions are used for it (none asks for a number), so an
        AI-worded question can never ask for that number again.
        """
        return bool({"scale", "result"} & set(self.state["dont_know"].get(fact_id, [])))

    def _ai_mode(self) -> bool:
        return self.state["mode"] == "ai" and not is_scripted_provider(self.provider)

    def _ai_fact(self, fact: dict[str, Any]) -> dict[str, Any]:
        out = {key: copy.deepcopy(fact.get(key)) for key in _AI_FACT_FIELDS if key in fact}
        out["id"] = str(fact.get("id"))
        for key in ("text", "organization", "title"):
            if isinstance(out.get(key), str):
                out[key] = redact_contacts(out[key], self.contact)
        out["skills"] = [redact_contacts(str(s), self.contact) for s in out.get("skills") or []]
        return out

    def _ai_state(self, fact_id: str, step: str) -> dict[str, Any]:
        focus = self.facts[fact_id]
        org = (focus.get("organization") or "").strip().lower()
        facts = [self._ai_fact(focus)]
        for extra in self.context_facts:
            same_org = org and (extra.get("organization") or "").strip().lower() == org
            if (
                str(extra.get("id")) != fact_id
                and extra.get("type") == "role"
                and same_org
                and extra.get("status") != "rejected"
                and extra.get("visibility", "resume") != "private"
            ):
                facts.append(self._ai_fact(extra))
        transcript = [
            {"role": line["role"], "text": line["text"]}
            for line in self.state["transcript"]
            if line.get("target_fact_id") == fact_id
        ]
        dont_know = list(self.state["dont_know"].get(fact_id, []))
        guidance = STEP_GUIDANCE[step]
        if {"scale", "result"} & set(dont_know):
            guidance = f"{guidance} {NO_NUMBER_GUIDANCE}"
        return {
            "facts": facts,
            "transcript": transcript,
            "focus_fact_ids": [fact_id],
            "ask_about": step,
            "guidance": guidance,
            "dont_know_steps": dont_know,
        }

    def _call_ai(self, fact_id: str, step: str) -> dict[str, Any] | None:
        """One provider call, or None (logged) when it is unavailable or unusable."""
        ai_state = self._ai_state(fact_id, step)
        try:
            assert_no_contact_data(json.dumps(ai_state, ensure_ascii=False), self.contact)
        except ContactDataLeak as exc:
            logger.warning("interview AI call skipped: contact data kinds=%s", exc.kinds)
            return None
        try:
            result = self.provider.interview_turn(ai_state, **self.provider_kwargs)
        except (AIUnavailable, AIOutputInvalid) as exc:
            logger.info("interview AI unavailable, using fixed questions: %s", type(exc).__name__)
            return None
        if not isinstance(result, dict) or result.get("kind") not in {
            "question",
            "proposal",
            "done",
        }:
            logger.warning("interview AI returned an unusable turn; using fixed questions")
            return None
        return result

    def _valid_question(
        self, result: dict[str, Any], fact_id: str, fact: dict[str, Any]
    ) -> str | None:
        question = result.get("question")
        problems = []
        if result.get("target_fact_id") != fact_id:
            problems.append("wrong_target")
        if not isinstance(question, str) or not question.strip():
            problems.append("empty_question")
        else:
            question = question.strip()
            if len(question) > MAX_QUESTION_CHARS:
                problems.append("question_too_long")
            if REDACTED in question or find_contact_data(question, self.contact):
                problems.append("contact_data")
            if not numbers_in(question) <= fact_numbers(fact):
                problems.append("question_suggests_number")
            if _LEADING_RE.search(question):
                problems.append("leading_question")
            if self._said_dont_know(fact_id):
                problems.append("question_after_dont_know")
        if problems:
            logger.info("interview AI question replaced: %s", ",".join(problems))
            return None
        return question

    def _keep_ai_proposals(
        self, result: dict[str, Any], fact_id: str, fact: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if result.get("question"):
            self._drop(fact_id, "ai", ["proposal_turn_shape"])
            return []
        answers = target_answers(self.state, fact_id)
        kept = []
        for raw in result.get("proposals") or []:
            if not isinstance(raw, dict):
                self._drop(fact_id, "ai", ["bad_shape"])
                continue
            proposal = {
                "replaces_fact_id": raw.get("replaces_fact_id"),
                "text": raw.get("text").strip() if isinstance(raw.get("text"), str) else None,
                "metrics": copy.deepcopy(raw.get("metrics")),
                "skills": copy.deepcopy(raw.get("skills")),
                "evidence_quote": raw.get("evidence_quote"),
            }
            if proposal["replaces_fact_id"] is not None:
                proposal["replaces_fact_id"] = str(proposal["replaces_fact_id"])
            reasons = check_proposal(
                proposal,
                answers=answers,
                base_fact=fact,
                target_fact_id=fact_id,
                dont_know_steps=self.state["dont_know"].get(fact_id, []),
                contact=self.contact,
            )
            if reasons:
                self._drop(fact_id, "ai", reasons)
                continue
            kept.append(proposal)
        return kept

    # ------------------------------------------------------------------ bookkeeping

    def _drop(self, fact_id: str, origin: str, reasons: list[str]) -> None:
        self.state["dropped"].append(
            {"target_fact_id": fact_id, "origin": origin, "reasons": list(reasons)}
        )
        # Reason codes only: never the proposal text, the quote or the answers.
        logger.info("interview proposal dropped origin=%s reasons=%s", origin, ",".join(reasons))

    def _next_target(self) -> None:
        cursor = self.state["cursor"]
        cursor["target"] += 1
        cursor["step"] = STEPS[0]
        cursor["asked"] = 0
        cursor["awaiting"] = None
        cursor.pop("ai_done", None)

    def _emit_question(self, fact_id: str, step: str, question: str) -> dict[str, Any]:
        cursor = self.state["cursor"]
        self.state["transcript"].append(
            {"role": "interviewer", "text": question, "target_fact_id": fact_id, "step": step}
        )
        cursor["asked"] += 1
        cursor["awaiting"] = "answer"
        return self._emit({"kind": "question", "question": question, "target_fact_id": fact_id})

    def _emit_proposals(
        self, fact_id: str, proposals: list[dict[str, Any]], *, origin: str = "ai"
    ) -> dict[str, Any]:
        turn_number = len(self.state["turns"]) + 1
        views = []
        for proposal in proposals:
            stored = {
                **proposal,
                "n": len(self.state["proposals"]),
                "status": "pending",
                "target_fact_id": fact_id,
                "origin": origin,
                "turn_number": turn_number,
                "fact_id": None,
            }
            self.state["proposals"].append(stored)
            views.append(proposal_view(stored))
        self._next_target()
        self.state["cursor"]["awaiting"] = "continue"
        turn = {"kind": "proposal", "target_fact_id": fact_id, "proposals": views}
        return self._emit(turn)

    def _finish(self) -> dict[str, Any]:
        self.state["status"] = "done"
        self.state["cursor"]["awaiting"] = None
        return self._emit({"kind": "done"})

    def _emit(self, turn: dict[str, Any]) -> dict[str, Any]:
        """Store the contract part of ``turn`` and return it decorated."""
        turn = {"turn_number": len(self.state["turns"]) + 1, **turn}
        self.state["turns"].append(copy.deepcopy(turn))
        return self._decorate(turn)

    def _decorate(self, turn: dict[str, Any]) -> dict[str, Any]:
        """Add ``target_fact`` and ``progress`` to a turn; a code-built proposal turn also gets
        ``write_own_text: true`` and ``note`` (the candidate writes the bullet themselves)."""
        targets = self.state["targets"]
        fact_id = turn.get("target_fact_id")
        total = len(targets)
        index = targets.index(fact_id) + 1 if fact_id in targets else total
        out = dict(turn)
        out["target_fact"] = copy.deepcopy(self.facts.get(fact_id)) if fact_id else None
        out["progress"] = {"index": index, "total": total}
        numbers = {p.get("n") for p in turn.get("proposals") or []}
        if any(
            p["n"] in numbers and p.get("origin") == "scripted" for p in self.state["proposals"]
        ):
            out["write_own_text"] = True
            out["note"] = WRITE_OWN_TEXT_NOTE
        return out


def _as_sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."
