"""Fact-cited cover letters: the template writer (AI_PROVIDER=none) and the citation checker.

Letter format
-------------
* One sentence per line, or several sentences on a line. Do not hard-wrap.
* A sentence that says anything about the candidate ends with its citations, before the final
  punctuation: ``Built a billing service in Go [fact:f_12].``
* Only the fixed courtesy sentences in ``NON_CLAIM_SENTENCES`` may appear without a citation.
  Every other sentence counts as a candidate claim.

Sentences end at ``. ! ? ;`` followed by a space or the end of the line, and also at ``;`` anywhere
and at ``. ! ?`` squeezed between a lowercase letter or digit and a capital (``Kubernetes.Built``).
Decimals (``3.5``) and names like ``Node.js`` stay whole. Each clause is checked on its own.

``verify_citations`` rejects a letter when a claim sentence

* has no citation, or has a citation anywhere but at its end,
* cites an unknown fact, or one that is not explicitly ``verified`` with ``visibility: resume``,
* contains a number (digits or words: "ten", "twelve thousand", "two lakh", "a dozen") that does
  not appear in the facts it cites, or
* contains a capitalised word or a known skill that does not appear in the cited facts' text,
  organization, title or skills (CLAUDE.md layer 3: no employer, product or skill outside the
  cited facts). The sentence's first word is checked too, unless it is a pronoun like "I".

The checker fails closed: a false rejection only means the letter is not saved.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

CITATION_RE = re.compile(r"\[fact:([^\]\s]+)\]")
TRAILING_CITATIONS_RE = re.compile(r"(?:\s*\[fact:[^\]\s]+\])+\s*[.!?;]?\s*$")
SENTENCE_SPLIT_RE = re.compile(
    r"(?<=[.!?;])\s+"  # sentence punctuation followed by whitespace
    r"|(?<=;)(?=\S)"  # a semicolon always ends a clause
    r"|(?<=[a-z0-9\)\]][.!?])(?=[A-Z])"  # "Kubernetes.Built" with no space
)
DIGIT_NUMBER = r"\d+(?:[.,]\d+)*"
NUMBER_TOKEN_RE = re.compile(DIGIT_NUMBER + r"|[a-z]+")
WORD_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#]*(?:[.\-][A-Za-z0-9+#]+)*")


def _words(text: str) -> list[str]:
    return text.split()


UNITS = {
    w: i
    for i, w in enumerate(
        _words(
            "zero one two three four five six seven eight nine ten eleven twelve thirteen "
            "fourteen fifteen sixteen seventeen eighteen nineteen"
        )
    )
}
TENS = {
    w: 10 * i
    for i, w in enumerate(_words("twenty thirty forty fifty sixty seventy eighty ninety"), 2)
}
SCALES = {
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "million": 1_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "billion": 1_000_000_000,
}
MULTIPLIERS = {"hundred": 100, "dozen": 12, "dozens": 12}

# Capitalised words that carry no name or skill: pronouns and function words a sentence may start
# with. Everything else that is capitalised must come from the cited facts.
NAME_STOPWORDS = frozenset(
    _words(
        "i i'm i've me my mine we our us a an the and or but also as at by for from in into of on "
        "to with while during this that these those it its there then here previously currently "
        "recently most later earlier since when where after before"
    )
)

# Lowercase spellings of skills and tools that are not ordinary English words. A claim that names
# one must cite a fact that mentions it. (Ambiguous words such as go, rest, swift, spring, react
# are left out; capitalised spellings of them are caught by the capitalised-word rule.)
KNOWN_SKILLS = frozenset(
    _words(
        """python java javascript typescript kotlin scala ruby php rust golang c++ c# sql nosql
    postgresql postgres mysql mongodb redis kafka rabbitmq elasticsearch kubernetes k8s docker
    terraform ansible jenkins aws gcp azure linux django fastapi flask node.js nodejs nextjs next.js
    angular vue vue.js graphql grpc pandas numpy pytorch tensorflow keras airflow hadoop pyspark
    snowflake bigquery tableau excel figma selenium cypress jest pytest html css tailwind
    sass webpack git github gitlab jira"""
    )
)

# Courtesy sentences that say nothing about the candidate. Compared case-insensitively.
NON_CLAIM_SENTENCES = frozenset(
    s.lower()
    for s in (
        "Dear Hiring Team,",
        "Dear Hiring Manager,",
        "I am writing to apply for this role.",
        "The points below come from my verified profile.",
        "Thank you for your time and consideration.",
        "I would welcome the chance to talk.",
        "Sincerely,",
        "Regards,",
        "Best regards,",
    )
)

# Fact fields a number may legitimately come from. Evidence quotes are deliberately excluded:
# a number in the source document that the candidate did not confirm is not a verified fact.
NUMBER_SOURCE_FIELDS = (
    "text",
    "title",
    "organization",
    "start_date",
    "end_date",
    "metrics",
    "skills",
)
# Fact fields a name, product or skill may come from.
NAME_SOURCE_FIELDS = ("text", "organization", "title", "skills")

LETTER_FACT_TYPES = ("bullet", "project", "award", "certification")


class CitationError(ValueError):
    """The letter failed the citation check."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("cover letter failed the citation check:\n- " + "\n- ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Problem:
    sentence: str
    reason: str

    def __str__(self) -> str:
        return f"{self.reason}: {self.sentence!r}"


def split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    for line in text.splitlines():
        for part in SENTENCE_SPLIT_RE.split(line.strip()):
            if part.strip():
                sentences.append(part.strip())
    return sentences


# ---- numbers ---------------------------------------------------------------------------------


def _fmt(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _digits(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def numbers_in(text: str) -> set[str]:
    """Every number in the text, digits or words, normalised: '12,000' and 'twelve thousand' are
    both '12000'; '1.2 lakh' is '120000'; 'a dozen' is '12'."""
    tokens = NUMBER_TOKEN_RE.findall(text.lower().replace("-", " "))
    found: set[str] = set()
    total = Decimal(0)
    current: Decimal | None = None
    in_number = False
    last = ""  # kind of the previous number token: digit, unit, tens, mult, scale

    def flush() -> None:
        nonlocal total, current, in_number, last
        if in_number:
            found.add(_fmt(total + (current or 0)))
        total, current, in_number, last = Decimal(0), None, False, ""

    for i, tok in enumerate(tokens):
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok[0].isdigit():
            value = _digits(tok)
            if value is None:
                continue
            flush()
            current, in_number, last = value, True, "digit"
        elif tok in UNITS or tok in TENS:
            value = Decimal(UNITS.get(tok, TENS.get(tok, 0)))
            # "twenty five" and "hundred five" add up; "five six", "12 five" or "twenty thirty"
            # are separate numbers.
            if last in ("unit", "digit") or (last == "tens" and (tok in TENS or UNITS[tok] >= 10)):
                flush()
            current = (current or 0) + value
            in_number, last = True, "tens" if tok in TENS else "unit"
        elif tok in MULTIPLIERS:
            if last == "scale" or (last == "mult" and tok in ("dozen", "dozens")):
                flush()
            current = (current if current is not None else Decimal(1)) * MULTIPLIERS[tok]
            in_number, last = True, "mult"
        elif tok in SCALES:
            total += (current if current is not None else Decimal(1)) * SCALES[tok]
            current, in_number, last = None, True, "scale"
        elif tok in ("a", "an") and (nxt in MULTIPLIERS or nxt in SCALES):
            flush()
            current, in_number, last = Decimal(1), True, "unit"
        elif (
            tok == "and"
            and in_number
            and (nxt in UNITS or nxt in TENS)
            and last
            in (
                "mult",
                "scale",
            )
        ):
            continue
        else:
            flush()
    flush()
    return found


def _strings(value: Any) -> Iterable[str]:
    if value is None:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, bool):
        return
    elif isinstance(value, int | float):
        yield str(value)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _strings(v)


def fact_numbers(fact: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for field in NUMBER_SOURCE_FIELDS:
        for s in _strings(fact.get(field)):
            found |= numbers_in(s)
    return found


# ---- names and skills ------------------------------------------------------------------------


def _word_forms(token: str) -> set[str]:
    low = token.lower()
    forms = {low}
    forms.update(p for p in re.split(r"[.\-]", low) if p)
    return forms


def fact_vocabulary(fact: dict[str, Any]) -> set[str]:
    """Lowercase words (and whole skill names) a claim citing this fact may use."""
    vocab: set[str] = set()
    for field in NAME_SOURCE_FIELDS:
        for s in _strings(fact.get(field)):
            vocab.add(s.strip().lower())
            for tok in WORD_TOKEN_RE.findall(s):
                vocab |= _word_forms(tok)
    return vocab


def unsupported_names(sentence: str, vocab: set[str]) -> list[str]:
    """Capitalised words and known skills in the sentence that the cited facts do not contain."""
    missing: list[str] = []
    for tok in WORD_TOKEN_RE.findall(sentence):
        low = tok.lower()
        if low in NAME_STOPWORDS:
            continue
        is_name = tok[0].isupper()
        if not (is_name or low in KNOWN_SKILLS):
            continue
        if low in vocab:
            continue
        if missing.count(tok) == 0:
            missing.append(tok)
    return missing


# ---- the check -------------------------------------------------------------------------------


def _fact_problem(fact: dict[str, Any] | None) -> str | None:
    """Fail closed: a fact counts only if it says it is verified and may go on a resume."""
    if fact is None:
        return "unknown fact id"
    status = fact.get("status")
    if status is None:
        return "fact status missing"
    if status != "verified":
        return f"fact is {status}, not verified"
    visibility = fact.get("visibility")
    if visibility is None:
        return "fact visibility missing"
    if visibility != "resume":
        return f"fact is {visibility}, not for a resume"
    return None


def check_citations(
    letter: str, facts: Iterable[dict[str, Any]]
) -> tuple[list[Problem], list[str]]:
    """Return (problems, fact ids cited in order of first use)."""
    by_id = {str(f["id"]): f for f in facts if isinstance(f, dict) and "id" in f}
    problems: list[Problem] = []
    cited: list[str] = []

    for sentence in split_sentences(letter):
        if " ".join(sentence.split()).lower() in NON_CLAIM_SENTENCES:
            continue
        ids = CITATION_RE.findall(sentence)
        if not ids:
            problems.append(Problem(sentence, "claim without a fact citation"))
            continue
        trailing = TRAILING_CITATIONS_RE.search(sentence)
        body = sentence[: trailing.start()] if trailing else sentence
        if not trailing or CITATION_RE.search(body):
            problems.append(Problem(sentence, "citation must end the sentence"))
            continue
        if not WORD_TOKEN_RE.search(body) and not numbers_in(body):
            problems.append(Problem(sentence, "citation without a claim"))
            continue

        allowed_numbers: set[str] = set()
        vocab: set[str] = set()
        ok = True
        for fid in ids:
            reason = _fact_problem(by_id.get(fid))
            if reason:
                problems.append(Problem(sentence, f"[fact:{fid}] {reason}"))
                ok = False
                continue
            allowed_numbers |= fact_numbers(by_id[fid])
            vocab |= fact_vocabulary(by_id[fid])
            if fid not in cited:
                cited.append(fid)
        if not ok:
            continue

        for number in sorted(numbers_in(body) - allowed_numbers):
            problems.append(Problem(sentence, f"number {number} is not in the cited facts"))
        for name in unsupported_names(body, vocab):
            problems.append(Problem(sentence, f"name/skill not in cited facts: {name}"))

    return problems, cited


def verify_citations(letter: str, facts: Iterable[dict[str, Any]]) -> list[str]:
    """Raise ``CitationError`` if any claim is uncited or unsupported; return cited fact ids."""
    problems, cited = check_citations(letter, list(facts))
    if problems:
        raise CitationError([str(p) for p in problems])
    return cited


# ---- template writer (AI_PROVIDER=none) ---------------------------------------------------


def _usable(fact: dict[str, Any]) -> bool:
    return (
        isinstance(fact, dict)
        and bool(fact.get("id"))
        and isinstance(fact.get("text"), str)
        and bool(fact["text"].strip())
        and _fact_problem(fact) is None
    )


def resume_fact_ids(resume: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    summary = resume.get("summary") or {}
    for fid in summary.get("fact_ids") or []:
        ids.append(str(fid))
    for section in resume.get("sections") or []:
        for bullet in section.get("bullets") or []:
            for fid in bullet.get("fact_ids") or []:
                ids.append(str(fid))
    return list(dict.fromkeys(ids))


def pick_facts(
    resume: dict[str, Any], facts: list[dict[str, Any]], limit: int = 3
) -> list[dict[str, Any]]:
    """Prefer facts the resume already cites, then other verified achievements."""
    usable = {str(f["id"]): f for f in facts if _usable(f) and f.get("type") in LETTER_FACT_TYPES}
    chosen = [fid for fid in resume_fact_ids(resume) if fid in usable]
    for fid in usable:
        if fid not in chosen:
            chosen.append(fid)
    return [usable[fid] for fid in chosen[:limit]]


def cite_fact(fact: dict[str, Any]) -> list[str]:
    """Render a fact's text verbatim, one cited sentence per sentence (or clause) of the fact."""
    tag = f"[fact:{fact['id']}]"
    out = []
    for piece in split_sentences(" ".join(fact["text"].split())):
        end = piece[-1] if piece[-1] in ".!?" else "."
        core = piece.rstrip(".!?; ")
        if core:
            out.append(f"{core} {tag}{end}")
    return out


def template_letter(resume: dict[str, Any], facts: list[dict[str, Any]]) -> str:
    """Build a short cover letter from verified fact text only. No AI involved."""
    lines = ["Dear Hiring Team,", "", "I am writing to apply for this role."]
    chosen = pick_facts(resume, facts)
    if chosen:
        lines.append("The points below come from my verified profile.")
        lines.append("")
        for fact in chosen:
            lines.extend(cite_fact(fact))
    lines += [
        "",
        "Thank you for your time and consideration.",
        "I would welcome the chance to talk.",
        "",
        "Sincerely,",
        "",
    ]
    return "\n".join(lines)
