"""Code checks on interview proposals. Claude writes words; code decides what may become a fact.

A proposal (from the AI, or the candidate's own text in AI_PROVIDER=none mode) may only use
what the candidate said in this interview about this fact, plus what the fact being rewritten
already states:

- ``evidence_quote`` is an exact span of ONE of the candidate's answers about the target fact
  (a code-built proposal may join whole answers with :data:`QUOTE_JOIN`);
- every metric value and every number in the text appears in the candidate's answers, or is
  already stated by the fact being rewritten (its text and metrics; date years never back a
  number), with a matching unit: a percentage only from a percentage, a count only from a count
  of the same kind of thing ("team of 4" never backs "4 services" or "4 million transactions");
- every metric value appears in ``evidence_quote`` itself (the contract's rule);
- no quantity claim the answers do not make ("4x", "doubled", "all", "zero");
- no verb, proficiency or achievement stronger than the answers and the original fact support
  (the honesty module's inflation ladders: "helped" never becomes "led");
- no private form answer (CTC, notice period, relocation, work authorisation);
- every skill (listed, or mentioned in the text) appears in the answers or the original fact;
- for AI text, every capitalised or mixed-case name (tool, product, employer) does too;
- after "I don't know" to the scale question there are no new metrics at all;
- no contact data and no redaction marker.

Each failed rule yields a reason code. Reasons never carry text, so they are safe to log.
"""

from __future__ import annotations

import re
from typing import Any

from app.ai.redact import REDACTED, find_contact_data
from app.domain import ContactInfo
from app.honesty.ladders import achievement_findings, proficiency_findings, verb_findings
from app.honesty.numbers import Number, extract_numbers, unsupported_numbers
from app.honesty.skills import find_skills, normalise_name
from app.honesty.text import STOPWORDS, word_list
from app.importers.private import PRIVATE_MARK, is_private_fact

QUOTE_JOIN = " / "
MAX_TEXT_CHARS = 1000
MIN_QUOTE_CHARS = 3

# Plain digits as typed ("20,000", "1,00,000", "3.5"), next to the scaled values that
# extract_numbers gives ("20k" -> 20000), so either spelling in an answer backs a number.
_RAW_NUMBER_RE = re.compile(r"(?<![\d.])(?:\d{1,3}(?:,\d{2})*,\d{3}(?!\d)|\d+)(?:\.\d+)?")
_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.+#][A-Za-z0-9+#]+)*\+*#?")
_SENTENCE_END_RE = re.compile(r"(?:[.!?;:]\s*|^\s*)$")


def _norm(value: float) -> float:
    return round(float(value), 6)


def numbers_in(text: str) -> set[float]:
    """Every number stated in ``text``: scaled values plus the digits exactly as typed."""
    text = text or ""
    values = {_norm(n.value) for n in extract_numbers(text)}
    for token in _RAW_NUMBER_RE.findall(text):
        try:
            values.add(_norm(float(token.replace(",", ""))))
        except ValueError:
            continue
    return values


def stated_numbers(text: str) -> set[float]:
    """Numbers a proposal text claims (scaled values only: "20k" claims 20000, not 20)."""
    return {_norm(n.value) for n in extract_numbers(text or "")}


def fact_numbers(fact: dict[str, Any] | None) -> set[float]:
    """Numbers the original fact already states: its text and metric values.

    Date years are left out on purpose: a start year must never back a count in a proposal.
    """
    if not fact:
        return set()
    values = numbers_in(str(fact.get("text") or ""))
    for metric in fact.get("metrics") or []:
        value = metric.get("value") if isinstance(metric, dict) else None
        if isinstance(value, int | float) and not isinstance(value, bool):
            values.add(_norm(value))
            values |= {n.value for n in metric_numbers(metric)}
    return values


# ---------------------------------------------------------------- units and number context

_SCALE_WORDS = word_list(
    """
    k hundred thousand thousands lakh lakhs lac lacs lpa crore crores cr million millions mn
    billion bn
    """
)
_CONTEXT_STOP = STOPWORDS | word_list(
    """
    about around approx approximately nearly almost roughly over more than less up some i we
    my our us me you it its was were is are be been had has have got went came down from to
    by per each every total only just like so very
    """
)
# Words for a count of people: "team of 4" backs "4 engineers" and "4-person team".
_PEOPLE = word_list(
    """
    people person persons engineer developer dev member team teammate folk report intern
    student participant colleague staff employee headcount hire peer junior senior fresher
    candidate
    """
)
_WINDOW = 3


def _stem_word(word: str) -> str:
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return "people" if w in _PEOPLE else w


def _content_words(words: list[str]) -> set[str]:
    out = set()
    for word in words:
        low = word.lower()
        if low in _CONTEXT_STOP or low in _SCALE_WORDS or len(low) < 2 and low != "x":
            continue
        out.add(_stem_word(low))
    return out


def number_context(text: str, number: Number) -> set[str]:
    """Content words within a few words before and after ``number`` in ``text``."""
    before = re.findall(r"[A-Za-z]+", text[: number.start])[-_WINDOW:]
    after = re.findall(r"[A-Za-z]+", text[number.start + len(number.raw) :])[:_WINDOW]
    return _content_words(before + after)


def metric_numbers(metric: Any) -> list[Number]:
    """The number a metric states, scaled by a scale word in its unit ("4 million ...")."""
    if not isinstance(metric, dict):
        return []
    value = metric.get("value")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return []
    rendered = f"{float(value):g} {metric.get('unit') or ''}".strip()
    found = [n for n in extract_numbers(rendered) if n.start == 0]
    return found[:1] or [Number(_norm(value), str(value), 0)]


def unit_words(unit: str) -> set[str]:
    """Content words of a metric unit, without scale words ("thousand requests/day")."""
    return _content_words(re.findall(r"[A-Za-z]+", unit or ""))


# An occurrence of a number in the support: (value, percent, context words).
Occurrence = tuple[float, bool, set[str]]


def occurrences(texts: list[str]) -> list[Occurrence]:
    out: list[Occurrence] = []
    for text in texts:
        for number in extract_numbers(text):
            out.append((number.value, number.percent, number_context(text, number)))
        for token in _RAW_NUMBER_RE.finditer(text):
            # The digits exactly as typed ("20" of "20k"), with the same context.
            value = _norm(float(token.group(0).replace(",", "")))
            raw = Number(value, token.group(0), token.start())
            out.append((raw.value, False, number_context(text, raw)))
    return out


def fact_occurrences(fact: dict[str, Any] | None) -> list[Occurrence]:
    """Numbers the original fact states (text and metrics, never date years)."""
    if not fact:
        return []
    out = occurrences([str(fact.get("text") or "")])
    for metric in fact.get("metrics") or []:
        if not isinstance(metric, dict):
            continue
        unit = str(metric.get("unit") or "")
        words = unit_words(unit)
        for number in metric_numbers(metric):
            percent = number.percent or "%" in unit
            out.append((number.value, percent, words))
            out.append((_norm(metric["value"]), percent, words))
    return out


def _unit_backed(value: float, percent: bool, words: set[str], support: list[Occurrence]) -> bool:
    """Some occurrence of ``value`` in ``support`` has the same kind (percent or not) and, when
    both sides name what is counted, shares a word with ``words``."""
    for s_value, s_percent, s_words in support:
        if s_value != value or s_percent != percent:
            continue
        if not words or not s_words or words & s_words:
            return True
    return False


def _year_like(number: Number) -> bool:
    return bool(re.fullmatch(r"(?:19|20)\d{2}", number.raw.strip()))


# Self-ratings that inflate a claim when the candidate never used them.
_PROFICIENCY_RE = re.compile(
    r"(?i)\b(experts?|expertise|mastery|mastered|master of|proficient|proficiency|specialist|"
    r"guru|seasoned|world[- ]class|in[- ]depth|extensive|deep (?:knowledge|expertise))\b"
)


def inflation_reasons(text: str, base_fact: dict[str, Any] | None, answers: list[str]) -> list[str]:
    """``stronger_verb`` when ``text`` claims more than the answers and the original fact back.

    Uses the honesty module's pre-judge ladders (verbs, proficiency, achievements) with the
    original fact plus a pseudo-fact made of the candidate's answers as the support set.
    """
    base = base_fact or {}
    support = [
        base,
        {"type": base.get("type") or "bullet", "text": "\n".join(answers), "skills": []},
    ]
    if (
        verb_findings(text, support)
        or proficiency_findings(text, support)
        or achievement_findings(text, support)
    ):
        return ["stronger_verb"]
    said = "\n".join([*answers, str(base.get("text") or "")]).lower()
    for match in _PROFICIENCY_RE.finditer(text):
        if match.group(0).lower() not in said:
            return ["stronger_verb"]
    return []


def private_reasons(text: str, quote: Any) -> list[str]:
    """``private_answer`` when the text or quote holds a private form answer (CTC, notice...)."""
    quote = quote if isinstance(quote, str) else ""
    if PRIVATE_MARK in text or PRIVATE_MARK in quote:
        return ["private_answer"]
    if is_private_fact({"text": text, "source_quote": quote}):
        return ["private_answer"]
    return []


def fact_vocabulary(fact: dict[str, Any] | None) -> str:
    """Everything the original fact already says: text, organization, title, skills."""
    if not fact:
        return ""
    pieces = [str(fact.get(key) or "") for key in ("text", "organization", "title")]
    pieces += [str(skill) for skill in fact.get("skills") or []]
    return "\n".join(pieces)


def contains_term(haystack: str, term: str) -> bool:
    """``term`` appears in ``haystack`` as a whole word, ignoring case."""
    term = term.strip()
    if not term:
        return False
    pattern = rf"(?<![A-Za-z0-9]){re.escape(term.lower())}(?![A-Za-z0-9+#])"
    return re.search(pattern, haystack.lower()) is not None


def _skill_keys(name: str) -> set[str]:
    """Canonical keys of one skill name, WITHOUT implied skills (Spring Boot does not back Java)."""
    keys = {m.key for m in find_skills(name, skill_context=True)}
    normalised = normalise_name(name)
    if normalised:
        keys.add(normalised)
    return keys


def _corpus_keys(corpus: str, fact: dict[str, Any] | None) -> set[str]:
    keys = {m.key for m in find_skills(corpus)}
    for skill in (fact or {}).get("skills") or []:
        keys |= _skill_keys(str(skill))
    return keys


def skill_supported(skill: str, corpus: str, corpus_keys: set[str]) -> bool:
    return contains_term(corpus, skill) or bool(_skill_keys(skill) & corpus_keys)


def named_terms(text: str) -> set[str]:
    """Capitalised or mixed-case words except an ordinary capitalised first word of a sentence."""
    terms = set()
    for match in _TERM_RE.finditer(text or ""):
        word = match.group(0)
        if word == "I" or not any(ch.isupper() for ch in word):
            continue
        if _SENTENCE_END_RE.search(text[: match.start()]) and not any(
            ch.isupper() for ch in word[1:]
        ):
            continue
        terms.add(word)
    return terms


def quote_in_answers(quote: str, answers: list[str], *, allow_joined: bool = False) -> bool:
    """``quote`` is an exact span of one answer; with ``allow_joined``, whole spans joined."""
    if not isinstance(quote, str) or len(quote.strip()) < MIN_QUOTE_CHARS:
        return False
    if any(quote in answer for answer in answers):
        return True
    if allow_joined and QUOTE_JOIN in quote:
        parts = quote.split(QUOTE_JOIN)
        return all(part.strip() and any(part in answer for answer in answers) for part in parts)
    return False


def check_proposal(
    proposal: dict[str, Any],
    *,
    answers: list[str],
    base_fact: dict[str, Any] | None,
    target_fact_id: str,
    dont_know_steps: list[str] | tuple[str, ...] = (),
    contact: ContactInfo | None = None,
    candidate_text: bool = False,
    allow_joined_quote: bool = False,
) -> list[str]:
    """Reason codes for every rule ``proposal`` breaks; an empty list means it passes.

    ``answers`` are the candidate's own text answers about ``target_fact_id`` (already free of
    contact data). ``base_fact`` is the fact being rewritten (or the target, for a new fact).
    ``candidate_text`` marks text the candidate typed: the capitalised-name rule is skipped
    for it (the candidate is the source), every other rule still applies.
    """
    reasons: list[str] = []
    text = proposal.get("text")
    quote = proposal.get("evidence_quote")
    metrics = proposal.get("metrics")
    skills = proposal.get("skills")
    replaces = proposal.get("replaces_fact_id")

    if not isinstance(text, str) or not text.strip():
        return ["empty_text"]
    if len(text) > MAX_TEXT_CHARS:
        reasons.append("text_too_long")
    if not isinstance(metrics, list) or not isinstance(skills, list):
        return [*reasons, "bad_shape"]
    if replaces is not None and replaces != target_fact_id:
        reasons.append("replaces_other_fact")

    if REDACTED in text or (isinstance(quote, str) and REDACTED in quote):
        reasons.append("redaction_marker")
    if find_contact_data(text, contact) or (
        isinstance(quote, str) and find_contact_data(quote, contact)
    ):
        reasons.append("contact_data")

    if not quote_in_answers(quote, answers, allow_joined=allow_joined_quote):
        reasons.append("evidence_quote_not_in_answers")

    reasons += private_reasons(text, quote)

    allowed = set().union(*(numbers_in(a) for a in answers)) if answers else set()
    allowed |= fact_numbers(base_fact)
    original = fact_numbers(base_fact)
    support = occurrences(answers) + fact_occurrences(base_fact)
    quote_numbers = numbers_in(quote) if isinstance(quote, str) else set()
    for metric in metrics:
        value = metric.get("value") if isinstance(metric, dict) else None
        unit = metric.get("unit") if isinstance(metric, dict) else None
        if not isinstance(value, int | float) or isinstance(value, bool) or not unit:
            reasons.append("bad_metric")
            continue
        number = metric_numbers(metric)[0]
        percent = number.percent or "%" in str(unit)
        if number.value not in allowed:
            reasons.append("metric_not_in_answers")
            continue
        if "scale" in dont_know_steps and number.value not in original:
            # The candidate said they don't know the scale: the bullet carries no new number.
            reasons.append("metric_after_dont_know")
        if number.value not in quote_numbers and _norm(value) not in quote_numbers:
            reasons.append("metric_not_in_quote")
        if not _unit_backed(number.value, percent, unit_words(str(unit)), support):
            reasons.append("metric_unit_mismatch")
    if stated_numbers(text) - allowed:
        reasons.append("number_not_in_answers")
    else:
        for number in extract_numbers(text):
            if _year_like(number):
                continue
            words = number_context(text, number)
            if not _unit_backed(number.value, number.percent, words, support):
                reasons.append("number_unit_mismatch")
                break
    support_facts = [
        {"text": "\n".join(answers)},
        {k: v for k, v in (base_fact or {}).items() if k not in {"start_date", "end_date"}},
    ]
    if unsupported_numbers(text, support_facts) and "number_not_in_answers" not in reasons:
        reasons.append("number_not_in_answers")
    reasons += inflation_reasons(text, base_fact, answers)

    corpus = "\n".join([*answers, fact_vocabulary(base_fact)])
    keys = _corpus_keys(corpus, base_fact)
    for skill in skills:
        if not isinstance(skill, str) or not skill.strip():
            reasons.append("bad_skill")
        elif not skill_supported(skill, corpus, keys):
            reasons.append("skill_not_in_answers")
    for mention in find_skills(text):
        if mention.key not in keys and not contains_term(corpus, mention.text):
            reasons.append("skill_not_in_answers")
            break
    if not candidate_text:
        for term in named_terms(text):
            if not contains_term(corpus, term):
                reasons.append("name_not_in_answers")
                break

    # Unique, in first-seen order.
    return list(dict.fromkeys(reasons))


def text_skills(
    text: str, proposal_skills: list[str], base_fact: dict[str, Any] | None, answers: list[str]
) -> list[str]:
    """Skills for the new fact: the proposal's, plus skills the text names, plus the original
    fact's skills that the text or the answers still mention. All are already checked."""
    out: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        key = normalise_name(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name.strip())

    for skill in proposal_skills:
        add(str(skill))
    for mention in find_skills(text):
        add(mention.text)
    said = "\n".join([text, *answers])
    for skill in (base_fact or {}).get("skills") or []:
        if contains_term(said, str(skill)) or _skill_keys(str(skill)) & {
            m.key for m in find_skills(said)
        }:
            add(str(skill))
    return out
