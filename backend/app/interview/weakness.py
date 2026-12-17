"""Pick the weakest facts to interview about. Pure code, no AI.

A fact is weak when it is vague ("worked on", "helped", "responsible for"...), has no number,
names no tool or skill, and is short. Only ``bullet``, ``role`` and ``project`` facts are
considered, in any status except ``rejected``, and never ``private`` ones (they never reach a
resume, so sharpening them gains nothing). Near-duplicates (the same claim imported from two
sources) are asked about once.
"""

from __future__ import annotations

import re
from typing import Any

from app.honesty.numbers import extract_numbers
from app.honesty.skills import find_skills

INTERVIEW_TYPES = frozenset({"bullet", "role", "project"})

# Vague verbs and phrases: they say the candidate was near the work, not what they did.
VAGUE_PHRASES = (
    "worked on",
    "working on",
    "works on",
    "involved in",
    "was involved",
    "responsible for",
    "helped",
    "helping",
    "assisted",
    "assisting",
    "part of",
    "handled",
    "handling",
    "took part",
    "participated",
    "contributed to",
    "supported",
)
_VAGUE_RE = re.compile(
    r"(?<![a-z])(?:" + "|".join(re.escape(p) for p in VAGUE_PHRASES) + r")(?![a-z])",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'+#.-]*")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
# Lines that describe the person rather than work ("Hard working, quick learner") or are
# headings/labels rather than claims. They are not bullets worth an interview.
_TRAIT_RE = re.compile(
    r"\b(hard[\s-]?working|quick learner|team player|self[\s-]?motivated|"
    r"communication (and|&) interpersonal|interpersonal skills|good communication|"
    r"headline|github bio|exposure to)\b",
    re.IGNORECASE,
)
_STOP = frozenset(
    re.findall(
        r"\w+",
        "a an and the of for to in on at with by from as is was were be been it its this that "
        "my our their i we",
    )
)

DUPLICATE_OVERLAP = 0.6


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(text or "")


def has_number(fact: dict[str, Any]) -> bool:
    """A metric, or a stated number in the text that is not a year."""
    if fact.get("metrics"):
        return True
    for number in extract_numbers(str(fact.get("text") or "")):
        if not _YEAR_RE.fullmatch(number.raw.strip()):
            return True
    return False


def has_skill(fact: dict[str, Any]) -> bool:
    return bool(fact.get("skills")) or bool(find_skills(str(fact.get("text") or "")))


def weakness(fact: dict[str, Any]) -> tuple[int, list[str]]:
    """``(score, reasons)``. Higher is weaker; 0 means nothing to ask about.

    Reasons are codes: vague_verb, no_number, no_skill, short.
    """
    text = str(fact.get("text") or "")
    if not text.strip():
        return 0, []
    score = 0
    reasons: list[str] = []
    if _VAGUE_RE.search(text):
        score += 3
        reasons.append("vague_verb")
    if not has_number(fact):
        score += 2
        reasons.append("no_number")
    if not has_skill(fact):
        score += 1
        reasons.append("no_skill")
    words = len(_words(text))
    if words < 6:
        score += 2
        reasons.append("short")
    elif words < 10:
        score += 1
        reasons.append("short")
    if fact.get("type") == "bullet":
        score += 1  # a bullet is a claim; a role or project line is mostly a heading
    if _TRAIT_RE.search(text):
        score -= 4  # personality traits and labels: no action, scale or result to ask about
    # Without a vague verb and with a number already stated, the fact is specific enough.
    if "vague_verb" not in reasons and "no_number" not in reasons:
        score = 0
    return max(score, 0), reasons


def _content(text: str) -> frozenset[str]:
    return frozenset(w.lower().strip(".") for w in _words(text) if w.lower() not in _STOP)


def _near_duplicate(a: frozenset[str], b: frozenset[str]) -> bool:
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) >= DUPLICATE_OVERLAP


def is_askable(fact: dict[str, Any]) -> bool:
    """Type bullet/role/project, not rejected, not private, with some text."""
    return (
        fact.get("type") in INTERVIEW_TYPES
        and fact.get("status") != "rejected"
        and fact.get("visibility", "resume") != "private"
        and bool(str(fact.get("text") or "").strip())
    )


def pick_weakest(facts: list[dict[str, Any]], n: int = 5) -> list[dict[str, Any]]:
    """The ``n`` weakest askable facts, weakest first (fewer if fewer qualify).

    Ties keep the input order. A fact that says nearly the same as one already picked is
    skipped, so one interview does not ask twice about the same claim.
    """
    if n <= 0:
        return []
    scored = []
    for index, fact in enumerate(facts):
        if not is_askable(fact):
            continue
        score, _reasons = weakness(fact)
        if score >= 3:
            scored.append((-score, index, fact))
    scored.sort(key=lambda item: (item[0], item[1]))
    picked: list[dict[str, Any]] = []
    picked_words: list[frozenset[str]] = []
    for _neg, _index, fact in scored:
        words = _content(str(fact.get("text") or ""))
        if any(_near_duplicate(words, other) for other in picked_words):
            continue
        picked.append(fact)
        picked_words.append(words)
        if len(picked) == n:
            break
    return picked
