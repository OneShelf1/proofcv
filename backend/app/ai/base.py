"""The AI provider interface and the logic every provider shares.

A provider exposes five calls (``extract_facts``, ``job_requirements``, ``tailor``, ``judge``,
``interview_turn``). :class:`BaseProvider` implements them once on top of one primitive,
``_complete(call)``, which each backend (Claude, Ollama) supplies. For every call it:

1. builds the prompt from :mod:`app.ai.prompts`, sending only the fact fields the task needs;
2. passes every piece of outgoing text through :func:`redact_contacts` and then
   :func:`assert_no_contact_data` (which raises rather than let contact data out);
3. records an ``ai_requests`` row (no text) for each attempt;
4. validates the answer against the full contract schema plus the rules the schema cannot
   express, retries once on invalid output, then raises :class:`AIOutputInvalid`.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol, Self, runtime_checkable

from sqlalchemy.orm import Session

from app.ai import prompts
from app.ai.log import record_ai_request
from app.ai.redact import REDACTED, assert_no_contact_data, redact_contacts
from app.ai.schemas import SchemaValidationError, validate
from app.config import Settings, get_settings
from app.domain import AIOutputInvalid, AIUnavailable, ContactInfo

logger = logging.getLogger("proofcv.ai")

Tier = Literal["fast", "smart"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]

# Fact fields an AI call may see. Never evidence, status bookkeeping or anything contact-like.
_FACT_FIELDS_FOR_AI = (
    "id",
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
)
_FACT_FIELDS_FOR_JUDGE = ("id", "text", "organization", "title", "metrics", "skills")
_QUESTION_ROLES = frozenset({"assistant", "interviewer", "question", "q"})
# Only these roles are the candidate's own words. Any other role (system, note, summary, ...)
# is neither shown as an answer nor usable as evidence.
_CANDIDATE_ROLES = frozenset({"candidate", "user", "answer", "a"})
# A comma is a thousands separator only when 2- or 3-digit groups follow and end on a
# 3-digit group (20,000 or 1,00,000), so "versions 1,2,3" stays three numbers.
_NUMBER_RE = re.compile(r"(?<!\d)(?:\d{1,3}(?:,\d{2})*,\d{3}(?!\d)|\d+)(?:\.\d+)?")
# Capitalised or mixed-case tokens (tool and product names: Kafka, Kubernetes, AWS, gRPC, C++,
# Node.js). The first word of a sentence is skipped; see _named_terms.
_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.+#][A-Za-z0-9+#]+)*\+*#?")
_SENTENCE_END_RE = re.compile(r"[.!?]\s*$|^\s*$")


@runtime_checkable
class AIProvider(Protocol):
    """What the rest of the backend calls. Every method raises AIUnavailable when no AI runs."""

    name: str

    def extract_facts(self, text: str, source_kind: str) -> list[dict[str, Any]]: ...

    def job_requirements(self, job_text: str) -> dict[str, Any]: ...

    def tailor(
        self, facts: list[dict[str, Any]], job: dict[str, Any], audience: str, max_pages: int
    ) -> dict[str, Any]: ...

    def judge(self, items: list[dict[str, Any]]) -> dict[str, Any]: ...

    def interview_turn(self, state: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class AICall:
    """One provider request, already free of contact data once it reaches ``_complete``."""

    purpose: str
    schema_name: str
    system: str
    user: str
    cached_blocks: tuple[str, ...] = ()
    tier: Tier = "fast"
    thinking: bool = False
    effort: Effort = "medium"
    max_tokens: int = 16000

    def outgoing_texts(self) -> tuple[str, ...]:
        return (self.system, *self.cached_blocks, self.user)


@dataclass(frozen=True)
class RawCompletion:
    """What a backend got back: the JSON text (or None) and usage numbers."""

    text: str | None
    model: str
    tokens_in: int
    tokens_out: int
    complete: bool = True  # False on refusal or truncation: treated as invalid output


@dataclass
class _Context:
    contact: ContactInfo | None = None
    session: Session | None = None
    user_id: uuid.UUID | None = None


def _coerce_user_id(user_id: uuid.UUID | str | None) -> uuid.UUID | None:
    """A UUID or None. A malformed id is rejected up front, before any billed call is made."""
    if user_id is None or isinstance(user_id, uuid.UUID):
        return user_id
    try:
        return uuid.UUID(str(user_id))
    except ValueError as exc:
        raise ValueError("user_id must be a UUID") from exc


class BaseProvider:
    """Shared prompt building, redaction, logging, validation and retry."""

    name = "base"
    max_attempts = 2  # first try plus one retry on schema-invalid output

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._ctx = _Context()

    # -- context ------------------------------------------------------------------------------

    def bind(
        self,
        *,
        contact: ContactInfo | None = None,
        session: Session | None = None,
        user_id: uuid.UUID | str | None = None,
    ) -> Self:
        """A copy of this provider that redacts ``contact`` and logs to ``session``.

        Importers receive a provider and call it positionally; binding first lets them redact
        the candidate's known contact values and record usage without new parameters.
        """
        bound = copy.copy(self)
        bound._ctx = _Context(contact=contact, session=session, user_id=_coerce_user_id(user_id))
        return bound

    def _context(self, contact, session, user_id) -> _Context:
        return _Context(
            contact=contact if contact is not None else self._ctx.contact,
            session=session if session is not None else self._ctx.session,
            user_id=_coerce_user_id(user_id) if user_id is not None else self._ctx.user_id,
        )

    # -- the backend primitive ----------------------------------------------------------------

    def model_for(self, tier: Tier) -> str:
        raise NotImplementedError

    def _complete(self, call: AICall) -> RawCompletion:
        """Send ``call`` and return the raw answer. Raise AIUnavailable if unreachable."""
        raise NotImplementedError

    # -- the shared pipeline ------------------------------------------------------------------

    def _redact_call(self, call: AICall, contact: ContactInfo | None) -> AICall:
        redacted = replace(
            call,
            system=redact_contacts(call.system, contact),
            user=redact_contacts(call.user, contact),
            cached_blocks=tuple(redact_contacts(b, contact) for b in call.cached_blocks),
        )
        for text in redacted.outgoing_texts():
            assert_no_contact_data(text, contact)
        return redacted

    def _run(
        self,
        call: AICall,
        ctx: _Context,
        check: Callable[[dict[str, Any], AICall], None] | None = None,
    ) -> dict[str, Any]:
        call = self._redact_call(call, ctx.contact)
        problems: list[str] = []
        for attempt in range(1, self.max_attempts + 1):
            attempt_call = call
            if attempt > 1:
                attempt_call = replace(call, user=f"{call.user}\n\n{prompts.RETRY_NOTE}")
                assert_no_contact_data(attempt_call.user, ctx.contact)
            raw = self._complete(attempt_call)
            record_ai_request(
                ctx.session,
                purpose=call.purpose,
                provider=self.name,
                model=raw.model,
                tokens_in=raw.tokens_in,
                tokens_out=raw.tokens_out,
                user_id=ctx.user_id,
            )
            try:
                return self._parse(raw, call, check)
            except (SchemaValidationError, ValueError) as exc:
                # Log only the error shape: schema paths and rule names, never output text.
                problems = exc.errors if isinstance(exc, SchemaValidationError) else [str(exc)]
                logger.warning(
                    "ai output invalid purpose=%s provider=%s attempt=%d errors=%d",
                    call.purpose,
                    self.name,
                    attempt,
                    len(problems),
                )
        raise AIOutputInvalid(
            f"{self.name} returned invalid {call.schema_name} output twice "
            f"({len(problems)} problem(s), first: {problems[0] if problems else 'unknown'})"
        )

    @staticmethod
    def _parse(
        raw: RawCompletion,
        call: AICall,
        check: Callable[[dict[str, Any], AICall], None] | None,
    ) -> dict[str, Any]:
        if not raw.complete or raw.text is None:
            raise ValueError("incomplete_output")
        try:
            data = json.loads(raw.text)
        except json.JSONDecodeError as exc:
            raise ValueError("not_json") from exc
        validate(call.schema_name, data)
        if check is not None:
            check(data, call)
        return data

    # -- the five calls -----------------------------------------------------------------------

    def extract_facts(
        self,
        text: str,
        source_kind: str,
        *,
        contact: ContactInfo | None = None,
        session: Session | None = None,
        user_id: uuid.UUID | str | None = None,
    ) -> list[dict[str, Any]]:
        """Candidate facts from one source (extracted_facts items, no id/status).

        Callers must still drop facts whose ``source_quote`` is not an exact span of the source.
        """
        call = AICall(
            purpose="extract_facts",
            schema_name="extracted_facts",
            system=prompts.EXTRACT_FACTS_SYSTEM,
            user=prompts.extract_facts_user(source_kind, text),
            tier="fast",
            effort="medium",
        )
        data = self._run(call, self._context(contact, session, user_id))
        return data["facts"]

    def job_requirements(
        self,
        job_text: str,
        *,
        contact: ContactInfo | None = None,
        session: Session | None = None,
        user_id: uuid.UUID | str | None = None,
    ) -> dict[str, Any]:
        call = AICall(
            purpose="job_requirements",
            schema_name="job_requirements",
            system=prompts.JOB_REQUIREMENTS_SYSTEM,
            user=prompts.job_requirements_user(job_text),
            tier="fast",
            effort="low",
        )
        return self._run(call, self._context(contact, session, user_id))

    def tailor(
        self,
        facts: list[dict[str, Any]],
        job: dict[str, Any],
        audience: str,
        max_pages: int,
        *,
        contact: ContactInfo | None = None,
        session: Session | None = None,
        user_id: uuid.UUID | str | None = None,
    ) -> dict[str, Any]:
        """A tailor_output draft. Only verified, resume-visible facts are sent."""
        usable = [
            _project(f, _FACT_FIELDS_FOR_AI)
            for f in facts
            if f.get("status") == "verified" and f.get("visibility", "resume") != "private"
        ]
        usable.sort(key=lambda f: str(f.get("id")))
        if not usable:
            return {
                "summary": None,
                "sections": [],
                "selected_fact_ids": [],
                "keyword_coverage": {"covered": [], "missing": []},
                "gaps": [],
            }
        call = AICall(
            purpose="tailor",
            schema_name="tailor_output",
            system=prompts.TAILOR_SYSTEM,
            cached_blocks=(prompts.profile_block(_dumps(usable)),),
            user=prompts.tailor_user(_dumps(job), audience, max_pages),
            tier="smart",
            thinking=True,
            effort="high",
        )
        return self._run(
            call,
            self._context(contact, session, user_id),
            check=lambda data, _call: _check_tailor(data),
        )

    def judge(
        self,
        items: list[dict[str, Any]],
        *,
        contact: ContactInfo | None = None,
        session: Session | None = None,
        user_id: uuid.UUID | str | None = None,
    ) -> dict[str, Any]:
        """judge_output: one verdict per item ``{"bullet_index", "text", "facts"}``."""
        if not items:
            return {"verdicts": []}
        lines = [
            {
                "bullet_index": item["bullet_index"],
                "text": item["text"],
                "facts": [_project(f, _FACT_FIELDS_FOR_JUDGE) for f in item.get("facts", [])],
            }
            for item in items
        ]
        expected = [line["bullet_index"] for line in lines]
        call = AICall(
            purpose="judge",
            schema_name="judge_output",
            system=prompts.JUDGE_SYSTEM,
            user=prompts.judge_user(_dumps(lines)),
            tier="fast",
            effort="medium",
        )
        return self._run(
            call,
            self._context(contact, session, user_id),
            check=lambda data, _call: _check_judge(data, expected),
        )

    def interview_turn(
        self,
        state: dict[str, Any],
        *,
        contact: ContactInfo | None = None,
        session: Session | None = None,
        user_id: uuid.UUID | str | None = None,
    ) -> dict[str, Any]:
        """The next interview turn.

        ``state``: ``facts`` (fact dicts; rejected ones are skipped), ``transcript`` (list of
        ``{"role": "interviewer"|"candidate", "text": str}``) and any other JSON-able keys
        (e.g. ``focus_fact_ids``), which are passed through as context.
        """
        facts = [
            _project(f, _FACT_FIELDS_FOR_AI)
            for f in state.get("facts", [])
            if f.get("status") != "rejected"
        ]
        facts.sort(key=lambda f: str(f.get("id")))
        transcript = state.get("transcript", [])
        context = {k: v for k, v in state.items() if k not in {"facts", "transcript"}}
        rendered = _render_transcript(transcript)
        call = AICall(
            purpose="interview_turn",
            schema_name="interview_turn",
            system=prompts.INTERVIEW_SYSTEM,
            cached_blocks=(prompts.profile_block(_dumps(facts)),),
            user=prompts.interview_user(_dumps(context), rendered),
            tier="smart",
            thinking=True,
            effort="medium",
            max_tokens=8000,
        )
        facts_by_id = {str(f.get("id")): f for f in facts}
        ctx = self._context(contact, session, user_id)
        answers = [redact_contacts(a, ctx.contact) for a in _candidate_answers(transcript)]
        return self._run(
            call,
            ctx,
            check=lambda data, _call: _check_interview(data, facts_by_id, answers),
        )


# ------------------------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------------------------


def _project(fact: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {key: fact.get(key) for key in fields if key in fact}


def _dumps(value: Any) -> str:
    # Sorted keys and fixed separators keep the cached profile block byte-stable.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(", ", ": "))


def _role(turn: dict[str, Any]) -> str:
    return str(turn.get("role", "")).strip().lower()


def _render_transcript(transcript: list[dict[str, Any]]) -> str:
    """Q/A lines. Turns whose role is neither a question nor the candidate are left out."""
    lines = []
    for turn in transcript:
        role = _role(turn)
        if role in _QUESTION_ROLES:
            lines.append(f"Q: {turn.get('text', '')}")
        elif role in _CANDIDATE_ROLES:
            lines.append(f"A: {turn.get('text', '')}")
    return "\n".join(lines) if lines else "(no questions asked yet)"


def _candidate_answers(transcript: list[dict[str, Any]]) -> list[str]:
    """The candidate's answers, one string per turn (only allow-listed candidate roles)."""
    return [str(turn.get("text", "")) for turn in transcript if _role(turn) in _CANDIDATE_ROLES]


def _numbers(text: str) -> set[float]:
    found = set()
    for token in _NUMBER_RE.findall(text):
        cleaned = token.replace(",", "")
        try:
            found.add(float(cleaned))
        except ValueError:
            continue
    return found


def _fact_numbers(fact: dict[str, Any]) -> set[float]:
    numbers = _numbers(str(fact.get("text") or ""))
    for key in ("start_date", "end_date"):
        numbers |= {float(part) for part in str(fact.get(key) or "").split("-") if part.isdigit()}
    for metric in fact.get("metrics") or []:
        value = metric.get("value") if isinstance(metric, dict) else None
        if isinstance(value, int | float):
            numbers.add(float(value))
    return numbers


def _contains_term(haystack: str, term: str) -> bool:
    """``term`` appears in ``haystack`` as a whole word, ignoring case."""
    pattern = rf"(?<![A-Za-z0-9]){re.escape(term.strip().lower())}(?![A-Za-z0-9+#])"
    return bool(term.strip()) and re.search(pattern, haystack.lower()) is not None


def _named_terms(text: str) -> set[str]:
    """Capitalised or mixed-case words in ``text`` except each sentence's first word.

    These are the tool, product and organisation names a proposal could slip in.
    """
    terms = set()
    for match in _TERM_RE.finditer(text):
        word = match.group(0)
        if not any(ch.isupper() for ch in word) or word == "I":
            continue
        if _SENTENCE_END_RE.search(text[: match.start()]) and not any(
            ch.isupper() for ch in word[1:]
        ):
            continue  # an ordinary capitalised first word ("Led", "Wrote")
        terms.add(word)
    return terms


def _fact_vocabulary(fact: dict[str, Any]) -> str:
    """All words a fact already states (text, organization, title, skills)."""
    pieces = [str(fact.get(key) or "") for key in ("text", "organization", "title")]
    pieces += [str(skill) for skill in fact.get("skills") or []]
    return "\n".join(pieces)


def _check_no_redaction_marker(texts: list[str | None], rule: str) -> None:
    if any(text and REDACTED in text for text in texts):
        raise ValueError(rule)


def _check_tailor(data: dict[str, Any]) -> None:
    """The draft must not carry the redaction marker onto a resume."""
    summary = data.get("summary")
    texts: list[str | None] = [summary.get("text") if isinstance(summary, dict) else summary]
    for section in data.get("sections") or []:
        texts += [bullet.get("text") for bullet in section.get("bullets") or []]
    _check_no_redaction_marker(texts, "tailor_output_contains_redaction_marker")


def _check_judge(data: dict[str, Any], expected: list[int]) -> None:
    got = [v["bullet_index"] for v in data["verdicts"]]
    if sorted(got) != sorted(expected):
        raise ValueError("judge_verdicts_do_not_match_lines")
    for verdict in data["verdicts"]:
        # supported=true with an issue (or false with issue "none") contradicts itself.
        if bool(verdict["supported"]) != (verdict["issue"] == "none"):
            raise ValueError("judge_verdict_contradicts_itself")


def _check_interview(
    data: dict[str, Any], facts_by_id: dict[str, dict[str, Any]], answers: list[str]
) -> None:
    """Rules from interview_turn's description that the structured-output subset can't express."""
    kind = data["kind"]
    question = data.get("question")
    target = data.get("target_fact_id")
    proposals = data.get("proposals")
    if target is not None and target not in facts_by_id:
        raise ValueError("unknown_target_fact_id")
    if kind == "question":
        if not question or not target or proposals:
            raise ValueError("question_turn_shape")
        # Never suggest a number: any number in the question must come from the target fact.
        if not _numbers(question) <= _fact_numbers(facts_by_id[target]):
            raise ValueError("question_suggests_number")
        _check_no_redaction_marker([question], "question_contains_redaction_marker")
    elif kind == "proposal":
        if not proposals or question:
            raise ValueError("proposal_turn_shape")
        for proposal in proposals:
            replaces = proposal["replaces_fact_id"]
            if replaces is None and not target:
                raise ValueError("new_fact_without_target")
            if replaces is not None and replaces not in facts_by_id:
                raise ValueError("unknown_replaces_fact_id")
            quote = proposal["evidence_quote"]
            # The quote must be a span of ONE answer, not text stitched across two.
            if not quote or not any(quote in answer for answer in answers):
                raise ValueError("evidence_quote_not_in_answers")
            _check_no_redaction_marker([proposal["text"]], "proposal_contains_redaction_marker")
            base = facts_by_id.get(replaces or target or "", {})
            quoted = _numbers(quote)
            for metric in proposal["metrics"]:
                if float(metric["value"]) not in quoted:
                    raise ValueError("metric_not_in_evidence_quote")
            if not _numbers(proposal["text"]) <= quoted | _fact_numbers(base):
                raise ValueError("proposal_number_not_stated")
            # No new skill, tool or name: each must come from the candidate's answers or from
            # the fact being replaced / the turn's target fact.
            known = "\n".join([*answers, _fact_vocabulary(base)])
            for skill in proposal["skills"]:
                if not _contains_term(known, str(skill)):
                    raise ValueError("proposal_skill_not_stated")
            for term in _named_terms(proposal["text"]):
                if not _contains_term(known, term):
                    raise ValueError("proposal_name_not_stated")
    elif question or proposals:
        raise ValueError("done_turn_shape")


def get_provider(settings: Settings | None = None) -> AIProvider:
    """The provider named by ``AI_PROVIDER`` (claude, ollama or none)."""
    settings = settings or get_settings()
    if settings.ai_provider == "claude":
        from app.ai.claude import ClaudeProvider

        return ClaudeProvider(settings)
    if settings.ai_provider == "ollama":
        from app.ai.ollama import OllamaProvider

        return OllamaProvider(settings)
    from app.ai.none import NoneProvider

    return NoneProvider(settings)


__all__ = [
    "AICall",
    "AIOutputInvalid",
    "AIProvider",
    "AIUnavailable",
    "BaseProvider",
    "RawCompletion",
    "get_provider",
]
