"""Context rules: a number, a scope word or a qualifier must keep the meaning its fact gives it.

The plain number rule (:mod:`app.honesty.numbers`) only asks whether a value appears somewhere
in the cited facts. These rules close the gaps that leaves:

- **Number binding** (:func:`number_context_findings`): a number in a line must be backed by a
  fact occurrence of the same value in the same unit and role. "8 years" is not backed by
  "8 months", "4 of the services" is not backed by "team of 4", "Hired 11 engineers" is not
  backed by "manages 11 people".
- **Relations between numbers**: "2 teams of 11 ... each" multiplies two numbers the facts give
  as a total; "from 18% to 7%" claims a change where the fact states a comparison ("7% vs 18%");
  "since 2021" must be the start of the fact that backs the rest of the claim.
- **Scope** (:func:`scope_findings`): "on her own" / "single-handedly" need a cited fact saying so;
  "the complete app" needs a cited fact with "complete" (or "entire", "whole", "full",
  "end-to-end") about the same thing, not about something else ("the complete backend").
- **Environment** (:func:`environment_findings`): "in production" needs a cited fact about
  production or a live system, not a staging figure.
- **Selective citation** (:func:`related_facts`): the other verified facts about the same
  project or certificate (same title, or naming the project), so a line cannot leave out the
  fact that qualifies it ("helped build", "a teammate built it", "expired Dec 2024").
- **Dropped qualifier** (:func:`expired_qualifier_findings`): a line naming a certificate that a
  cited or same-certificate fact says has expired must say so.

Everything is deterministic and never logs text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.honesty.numbers import _SCALES, Number, extract_numbers
from app.honesty.text import STOPWORDS, stem, word_list

# ---------------------------------------------------------------- number binding

TIME_UNITS: dict[str, str] = {
    "year": "year",
    "yr": "year",
    "month": "month",
    "mo": "month",
    "week": "week",
    "wk": "week",
    "day": "day",
    "hour": "hour",
    "hr": "hour",
    "minute": "minute",
    "min": "minute",
    "second": "second",
    "sec": "second",
    "m": "minute",
    "h": "hour",
    "ms": "ms",
    "millisecond": "ms",
}
# Words that count people on a team (not users or customers of a product).
PEOPLE = word_list(
    """
    people person engineer developer member junior report teammate friend intern hire employee
    staff folk colleague analyst tester designer programmer architect contractor fte headcount
    candidate senior lead manager
    """
)
# Verbs that give a count its role: a hiring count is not a team size.
ROLE_FAMILIES: dict[str, frozenset[str]] = {
    "hire": word_list("hired hire hires hiring recruited recruit recruits recruiting onboarded"),
    "screen": word_list("screened screen screens screening shortlisted"),
    "interview": word_list("interviewed interviewing"),
    "mentor": word_list("mentored mentor mentors mentoring coached coaching coaches"),
    "train": word_list("trained trains training upskilled"),
}
_ROLE_OF = {w: role for role, words in ROLE_FAMILIES.items() for w in words}
_APPROX = word_list(
    "about approx approximately around over nearly almost roughly some more than ~ close to "
    "upwards of a an the total"
)
_GROUP_WORDS = word_list("team teams group groups squad squads pod pods crew")
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’]*|\d[\d,.]*|[^\sA-Za-z\d]")


@dataclass(frozen=True)
class NumberContext:
    """What a number counts: a time unit, people, or other nouns, and the verb that counts it."""

    value: float
    unit: str | None  # "time:<unit>", "people" or None
    nouns: frozenset[str]
    role: str | None
    source: str = ""

    @property
    def unknown(self) -> bool:
        return self.unit is None and not self.nouns


def _is_time(word: str) -> str | None:
    return TIME_UNITS.get(stem(word))


# Count nouns that name the same thing: "200 attendees" is backed by "200 participants".
_NOUN_GROUPS = (
    "attendee participant delegate registrant visitor",
    "student learner trainee",
    "request call query hit",
    "service microservice",
    "repo repository",
    "app application",
    "doc document",
    "ticket issue",
    "client customer",
)
_CANON: dict[str, str] = {
    stem(w): group.split()[0] for group in _NOUN_GROUPS for w in group.split()
}


def _classify(words: list[str]) -> tuple[str | None, frozenset[str]]:
    nouns = frozenset(_CANON.get(stem(w), stem(w)) for w in words if stem(w) not in STOPWORDS)
    if words:
        unit = _is_time(words[0])
        if unit:
            return f"time:{unit}", nouns
    if nouns & PEOPLE:
        return "people", nouns
    return None, nouns


def _skip_number(number: Number) -> bool:
    """Years, percentages, percentiles, ordinals and fiscal years are checked elsewhere."""
    raw = number.raw.strip()
    if number.percent or not re.match(r"[\d]|(?i:[a-z]+)", raw):
        return True
    if raw[:1].lower() == "p" and raw[1:].isdigit():
        return True
    if raw.upper().startswith("FY"):
        return True
    if 1950 <= number.value <= 2100 and float(number.value).is_integer():
        return True
    return bool(
        re.fullmatch(
            r"(?i)first|second|third|fourth|fifth|sixth|seventh|eighth|"
            r"ninth|tenth",
            raw,
        )
    )


def _context_at(text: str, number: Number) -> NumberContext:
    after = _TOKEN_RE.findall(text[number.start + len(number.raw) :])
    i = 0
    while i < len(after) and after[i] in {"-", "+", "‑"}:
        i += 1
    if i < len(after) and after[i].lower() == "of":
        i += 1
        while i < len(after) and after[i].lower() in {"the", "our", "her", "his", "its", "their"}:
            i += 1
    words: list[str] = []
    while i < len(after) and len(words) < 4:
        tok = after[i]
        low = tok.lower()
        if not re.fullmatch(r"[A-Za-z][A-Za-z'’]*", tok) or low in STOPWORDS:
            break
        if low in _SCALES and not words:
            i += 1
            continue
        if tok[0].islower() and re.fullmatch(r"[a-z]{3,}(?:ing|ed)", low) and not _is_time(low):
            break
        words.append(tok)
        i += 1
        if i < len(after) and after[i] == "-" and words:
            i += 1  # "24-hour", "11-person"
    unit, nouns = _classify(words)

    before = _TOKEN_RE.findall(text[: number.start])
    # "team of 4", "a group of 11": the number counts people.
    if (
        unit is None
        and len(before) >= 2
        and before[-1].lower() == "of"
        and before[-2].lower() in _GROUP_WORDS
    ):
        unit = "people"
    role = None
    for tok in reversed(before[-6:]):
        low = tok.lower()
        if low in _APPROX or low in {"+", "~", ","}:
            continue
        role = _ROLE_OF.get(low)
        break
    if role is None:
        role = next((_ROLE_OF[w.lower()] for w in words if w.lower() in _ROLE_OF), None)
    return NumberContext(number.value, unit, nouns, role, "text")


def _metric_contexts(metric: Any) -> list[NumberContext]:
    if not isinstance(metric, dict):
        return []
    value = metric.get("value")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return []
    unit_text = str(metric.get("unit") or "")
    if "%" in unit_text or re.search(r"\bper\s?cent", unit_text, re.I):
        return []
    words = re.findall(r"[A-Za-z]+", unit_text)
    scales = [w.lower() for w in words if w.lower() in _SCALES]
    words = [w for w in words if w.lower() not in _SCALES and w.lower() not in STOPWORDS]
    values = [round(float(value) * _SCALES[s], 6) for s in scales] or [round(float(value), 6)]
    unit, nouns = _classify(words)
    if unit is None and any(_is_time(w) for w in words):
        unit = f"time:{_is_time(next(w for w in words if _is_time(w)))}"
    role = next((_ROLE_OF[w.lower()] for w in words if w.lower() in _ROLE_OF), None)
    return [NumberContext(v, unit, nouns, role, "metric") for v in values]


def fact_number_contexts(fact: dict[str, Any]) -> list[NumberContext]:
    """Every counted number a fact states (text and metrics), with its context."""
    out: list[NumberContext] = []
    text = fact.get("text")
    if isinstance(text, str):
        out.extend(_context_at(text, n) for n in extract_numbers(text) if not _skip_number(n))
    for metric in fact.get("metrics") or []:
        out.extend(_metric_contexts(metric))
    return out


def _compatible(line: NumberContext, fact: NumberContext) -> bool:
    if line.role and line.role != fact.role:
        return False
    if line.unknown or fact.unknown:
        return True
    if line.unit and line.unit.startswith("time:"):
        if fact.unit == line.unit:
            return True
        unit_word = line.unit.split(":", 1)[1]
        return fact.unit is None and any(TIME_UNITS.get(n) == unit_word for n in fact.nouns)
    if line.unit == "people":
        return fact.unit == "people" or bool(line.nouns & fact.nouns)
    if fact.unit and fact.unit.startswith("time:"):
        return False
    return bool(line.nouns & fact.nouns)


def _describe(ctx: NumberContext) -> str:
    if ctx.role:
        return f"a {ctx.role} count"
    if ctx.unit and ctx.unit.startswith("time:"):
        return ctx.unit.split(":", 1)[1] + "s"
    if ctx.unit == "people":
        return "people"
    return " ".join(sorted(ctx.nouns)) or "something else"


def binding_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """Numbers whose value is in a cited fact, but only in another unit or role."""
    by_value: dict[float, list[NumberContext]] = {}
    for fact in facts:
        for ctx in fact_number_contexts(fact):
            by_value.setdefault(ctx.value, []).append(ctx)
    out: list[str] = []
    for number in extract_numbers(text):
        if _skip_number(number):
            continue
        backing = by_value.get(number.value)
        if not backing:
            continue  # the plain number rule reports a value no cited fact has
        ctx = _context_at(text, number)
        if any(_compatible(ctx, f) for f in backing):
            continue
        what = ", ".join(sorted({_describe(f) for f in backing}))
        out.append(
            f"{number.raw} ({_describe(ctx)}) is in the cited facts only as {what}; "
            "a number must keep its unit and role"
        )
    return out


# ---------------------------------------------------------------- relations between numbers

_EACH_RE = re.compile(
    r"\b(?:each|apiece)\b(?!\s+(?:week|month|day|year|quarter|sprint|time|release|night|"
    r"morning|of|other|one)\b)",
    re.IGNORECASE,
)
_GROUPS_OF_RE = re.compile(
    r"(?<![\w.])(?P<n>\d+|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?P<noun>[A-Za-z-]+s)\s+of\s+(?:about\s+|around\s+|approx\.?\s+)?(?P<m>\d+)\b",
    re.IGNORECASE,
)
_TOTAL_RE = re.compile(r"\b(?:in all|in total|total|altogether|combined|overall)\b", re.I)


def _distributive(text: str) -> str | None:
    """'2 teams of 11 engineers' or '11 engineers each': one number per member of a group."""
    for clause in re.split(r"[;.]", text):
        nums = [n for n in extract_numbers(clause) if not n.percent]
        if not nums:
            continue
        m = _EACH_RE.search(clause)
        if m and any(n.start < m.start() for n in nums):
            return m.group(0)
        g = _GROUPS_OF_RE.search(clause)
        if g and not _TOTAL_RE.search(clause):
            first = g.group("n").lower()
            if first not in {"1", "one"}:
                return g.group(0)
    return None


def distributive_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    claim = _distributive(text)
    if claim is None:
        return []
    if any(_distributive(str(f.get("text") or "")) for f in facts):
        return []
    return [
        f"'{claim}' gives a number per group; no cited fact does, so it multiplies the facts' total"
    ]


_CHANGE_FROM_RE = re.compile(
    r"\bfrom\s+(?:about\s+|around\s+|approx\.?\s+|~\s*|nearly\s+)?$", re.IGNORECASE
)
_CHANGE_TO_RE = re.compile(
    r"^\s*(?:%|[A-Za-z]{1,12}(?:\s+[A-Za-z()]{1,12})?)?\s*(?:to|→|->|down to|up to)\s*"
    r"(?:about\s+|around\s+|approx\.?\s+|~\s*|nearly\s+)?$",
    re.IGNORECASE,
)
_FACT_CHANGE_RE = re.compile(
    r"^\s*(?:%|[A-Za-z]{1,12}(?:\s+[A-Za-z()]{1,12})?)?\s*(?:,\s*)?(?:to|→|->|–|-|down to|up to)"
    r"\s*(?:about\s+|around\s+|approx\.?\s+|~\s*|nearly\s+)?$",
    re.IGNORECASE,
)
_COMPARE_RE = re.compile(r"\b(?:vs|versus|against|compared|average|avg|benchmark)\b", re.I)


def _changes(text: str, pattern: re.Pattern[str], need_from: bool) -> list[tuple[Number, Number]]:
    nums = extract_numbers(text)
    out: list[tuple[Number, Number]] = []
    for a, b in zip(nums, nums[1:], strict=False):
        between = text[a.start + len(a.raw) : b.start]
        if _COMPARE_RE.search(between) or not pattern.match(between):
            continue
        if need_from and not _CHANGE_FROM_RE.search(text[max(0, a.start - 20) : a.start]):
            continue
        out.append((a, b))
    return out


_ARROW_RE = re.compile(r"^\s*%?\s*(?:->|→|=>|⟶)\s*(?:about\s+|around\s+|~\s*)?$")
_CHANGE_VERB_RE = re.compile(
    r"\b(?:cut|cuts|cutting|dropped|drops|dropping|reduced|reduces|reducing|fell|falls|"
    r"falling|rose|rises|rising|increased|increases|increasing|decreased|decreases|"
    r"decreasing|lowered|lowers|lowering|raised|raises|raising|grew|grows|growing|improved|"
    r"improves|improving|brought|brings|boosted|boosts|slashed|slashes|halved|"
    r"declined|declines|jumped|jumps)\b[^.;]*$",
    re.IGNORECASE,
)
_TO_FROM_RE = re.compile(
    r"^\s*%?\s*(?:,\s*)?(?:down\s+|up\s+)?from\s*(?:about\s+|around\s+|~\s*|nearly\s+)?$",
    re.IGNORECASE,
)
_TO_BEFORE_RE = re.compile(r"\bto\s+(?:about\s+|around\s+|~\s*|nearly\s+)?$", re.I)


def _change_claims(text: str) -> list[tuple[Number, Number]]:
    """(before, after) pairs a line claims as a change.

    Forms: "from A to B"; "A -> B" / "A → B"; "<change verb> ... A to B" ("dropped 18% to 7%");
    "to B from A" ("cut attrition to 7% from 18%").
    """
    claims = _changes(text, _CHANGE_TO_RE, need_from=True)
    nums = extract_numbers(text)
    for a, b in zip(nums, nums[1:], strict=False):
        if (a, b) in claims:
            continue
        between = text[a.start + len(a.raw) : b.start]
        if _COMPARE_RE.search(between):
            continue
        before = text[: a.start]
        if _ARROW_RE.match(between):
            claims.append((a, b))
        elif _TO_FROM_RE.match(between) and _TO_BEFORE_RE.search(before[-20:]):
            claims.append((b, a))
        elif _CHANGE_TO_RE.match(between) and _CHANGE_VERB_RE.search(
            re.split(r"[;.,]", before)[-1]
        ):
            claims.append((a, b))
    return claims


def change_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """A claimed change (from A to B, A -> B, to B from A, cut A to B) must be a stated change.

    A cited fact must state the same change, not a comparison ("7% vs site average 18%").
    """
    claims = _change_claims(text)
    if not claims:
        return []
    backed: set[tuple[float, float]] = set()
    for fact in facts:
        for a, b in _changes(str(fact.get("text") or ""), _FACT_CHANGE_RE, need_from=False):
            backed.add((a.value, b.value))
        for a, b in _change_claims(str(fact.get("text") or "")):
            backed.add((a.value, b.value))
        before = [m for m in fact.get("metrics") or [] if "before" in str(m.get("unit", ""))]
        after_ = [m for m in fact.get("metrics") or [] if "after" in str(m.get("unit", ""))]
        for m1 in before:
            for m2 in after_:
                if isinstance(m1.get("value"), int | float) and isinstance(
                    m2.get("value"), int | float
                ):
                    backed.add((round(float(m1["value"]), 6), round(float(m2["value"]), 6)))
    out: list[str] = []
    for a, b in claims:
        if (a.value, b.value) not in backed:
            out.append(
                f"'{a.raw} -> {b.raw}' claims a change; no cited fact states that change "
                "(a comparison is not a reduction)"
            )
    return out


_SINCE_RE = re.compile(
    r"\bsince\s+(?:(?:early|mid|late)\s+)?(?:the\s+)?(?:[A-Za-z]{3,9}\.?\s+)?"
    r"(?P<year>(?:19|20)\d{2})\b",
    re.IGNORECASE,
)


def _start_years(fact: dict[str, Any]) -> set[int]:
    years: set[int] = set()
    start = fact.get("start_date")
    if isinstance(start, str) and re.match(r"\d{4}", start):
        years.add(int(start[:4]))
    for m in _SINCE_RE.finditer(str(fact.get("text") or "")):
        years.add(int(m.group("year")))
    return years


def since_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """'since Y' must be when the backed claim started: the start of a fact backing the line."""
    out: list[str] = []
    for m in _SINCE_RE.finditer(text):
        year = int(m.group("year"))
        clause = re.split(r"[;.]", text[: m.start()])[-1]
        values = {n.value for n in extract_numbers(clause) if not _skip_number(n) and not n.percent}
        backing = (
            [f for f in facts if values & {c.value for c in fact_number_contexts(f)}]
            if values
            else []
        )
        pool = backing or facts
        if not any(year in _start_years(f) for f in pool):
            out.append(
                f"'since {year}' is not when the cited claim started (the facts backing it start "
                f"in {
                    ', '.join(str(y) for y in sorted(set().union(*map(_start_years, pool))))
                    or 'an unstated year'
                })"
            )
    return out


_GROW_TO_RE = re.compile(
    r"\b(?P<verb>grew|grow|grows|growing|grown|expanded|expands|expanding|"
    r"doubled|tripled|built\s+up|ramped\s+up)\b(?P<mid>[^.;,]{0,40}?)"
    r"\bto\s+(?:about\s+|around\s+|over\s+|~\s*|nearly\s+)?(?P<num>\d[\d,.]*\+?)",
    re.IGNORECASE,
)
_FACT_GROWTH_RE = re.compile(
    r"\b(?:grew|grow|grows|growing|grown|growth|expanded|expanding|expansion|scaled|scaling|"
    r"doubled|tripled|built\s+up|ramped\s+up|hired|recruited|added|from\s+\d[\d,.]*\s*"
    r"(?:[A-Za-z]+\s+)?to)\b",
    re.IGNORECASE,
)


def growth_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """'Grew the team to 11' claims a change from a smaller start; a cited fact must state growth.

    A fact that only gives the current size ('manages 11 people') does not back it.
    """
    out: list[str] = []
    for m in _GROW_TO_RE.finditer(text or ""):
        if re.search(r"\bfrom\b", m.group("mid"), re.I):
            continue  # "from A to B" is checked by change_findings
        if any(_FACT_GROWTH_RE.search(str(f.get("text") or "")) for f in facts):
            continue
        out.append(
            f"'{m.group(0)}' claims growth to {m.group('num')}; no cited fact gives a starting "
            "size or says it grew"
        )
    return out


def number_context_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """Every number-context finding for one line (the details for ``number_not_in_facts``)."""
    return (
        binding_findings(text, facts)
        + distributive_findings(text, facts)
        + change_findings(text, facts)
        + since_findings(text, facts)
        + growth_findings(text, facts)
    )


# ---------------------------------------------------------------- environment

_PROD_RE = re.compile(r"\b(?:production|prod)\b", re.IGNORECASE)
_LIVE_RE = re.compile(
    r"\b(?:production|prod|live|went live|go-live|real users|customers|deployed to users)\b",
    re.IGNORECASE,
)


_WEAK_LIVE_RE = re.compile(
    r"\b(?:live|real[-\s]world|real\s+users|customers|in\s+the\s+wild)\b", re.IGNORECASE
)
_STAGING_RE = re.compile(
    r"\b(?:staging|test|sandbox|mock|pilot|dev|demo|prototype|poc)\b", re.IGNORECASE
)


def environment_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """'in production' needs a cited fact about production or a live system.

    Softer live words ('live requests', 'real users', 'customers') are flagged only when the
    cited facts put the figure in a staging, demo or test setting and never say it went live.
    """
    m = _PROD_RE.search(text or "")
    weak = None if m else _WEAK_LIVE_RE.search(text or "")
    if not m and not weak:
        return []
    if any(_LIVE_RE.search(str(f.get("text") or "")) for f in facts):
        return []
    for metric in (m2 for f in facts for m2 in f.get("metrics") or []):
        if isinstance(metric, dict) and _LIVE_RE.search(str(metric.get("unit") or "")):
            return []
    staging = any(_STAGING_RE.search(str(f.get("text") or "")) for f in facts)
    if weak:
        if not staging:
            return []
        return [f"'{weak.group(0)}' but the cited facts state a staging or test setting"]
    why = "a staging or test setting" if staging else "no production use"
    return [f"'{m.group(0)}' but the cited facts state {why}"]


# ---------------------------------------------------------------- scope

_SOLO_RE = re.compile(
    r"\bon\s+(?:her|his|my|their|its)\s+own\b|\bsingle[-\s]?handed(?:ly)?\b|\bsolo\b|"
    r"\bby\s+(?:her|him|my|them|one)sel(?:f|ves)\b|\balone\b|\bindependently\b|\bsole(?:ly)?\b|"
    r"\bunassisted\b|\bwithout\s+(?:any\s+)?help\b|\bone[-\s](?:wo)?man\b|\bsingle[-\s]person\b|"
    r"\bwith\s+no\s+help\b|\bsingle[-\s]developer\b|\bsole\s+developer\b",
    re.IGNORECASE,
)
_WHOLE_RE = re.compile(
    r"(?<![\w-])(?P<w>complete|completely|entire|entirely|whole|end[-\s]to[-\s]end|full|fully)"
    r"(?![\w-])",
    re.IGNORECASE,
)
_OBJ_STOP = word_list(
    "and or with using in on at for from to by via across into under through during while "
    "which that who as but including"
)


def _scope_objects(text: str) -> list[tuple[str, frozenset[str]]]:
    """(scope word, words of what it covers) for each whole-scope word in ``text``."""
    out: list[tuple[str, frozenset[str]]] = []
    for m in _WHOLE_RE.finditer(text):
        tail = re.split(r"[,;:.()\[\]]", text[m.end() :], maxsplit=1)[0]
        words: list[str] = []
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9'’]*", tail):
            low = tok.lower()
            if low in _OBJ_STOP and words:
                break
            if low in STOPWORDS:
                continue
            words.append(stem(low))
            if len(words) >= 3:
                break
        out.append((m.group("w"), frozenset(words)))
    return out


def scope_findings(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """Bigger-scope words ('on her own', 'the complete app') that no cited fact backs."""
    out: list[str] = []
    fact_texts = [str(f.get("text") or "") for f in facts]
    solo = _SOLO_RE.search(text or "")
    if solo and not any(_SOLO_RE.search(t) for t in fact_texts):
        out.append(f"'{solo.group(0)}' claims sole work; no cited fact says so")
    fact_scopes = [obj for t in fact_texts for _w, obj in _scope_objects(t)]
    for word, objects in _scope_objects(text or ""):
        if not objects:
            continue
        if any(objects & fobj for fobj in fact_scopes):
            continue
        out.append(
            f"'{word} {' '.join(sorted(objects))}' claims the whole of it; the cited facts give "
            "that scope to nothing it names"
        )
    return out


# ---------------------------------------------------------------- related facts

_ROLE_TYPES = frozenset({"role"})
_KEY_TYPES = frozenset({"project", "certification", "award", "bullet", "education"})


def _title_key(title: Any) -> str | None:
    if not isinstance(title, str) or not title.strip():
        return None
    first = re.split(r"\s+[-–—]\s+|:|\(|,", title, maxsplit=1)[0]
    key = re.sub(r"[^a-z0-9]", "", first.lower())
    return key if len(key) >= 4 else None


def _role_titles(facts_by_id: dict[str, dict[str, Any]]) -> set[str]:
    return {
        key
        for f in facts_by_id.values()
        if f.get("type") in _ROLE_TYPES and (key := _title_key(f.get("title")))
    }


def _project_phrase(fact: dict[str, Any]) -> str | None:
    title = fact.get("title")
    if fact.get("type") not in {"project", "certification"} or not isinstance(title, str):
        return None
    first = re.split(r"\s+[-–—]\s+|:|\(", title, maxsplit=1)[0].strip()
    return first.lower() if len(first.split()) >= 2 else None


def related_facts(
    text: str,
    cited: list[str],
    facts_by_id: dict[str, dict[str, Any]],
    usable: Any,
) -> list[dict[str, Any]]:
    """Verified facts not cited by the line that are about the same project or certificate.

    Same entity means: the same title key as a cited project/certificate/bullet fact (role
    titles left out, so a role does not pull in every bullet of the job), or text that names a
    cited or line-named project or certificate ("payout reconciliation service").
    """
    roles = _role_titles(facts_by_id)
    cited_set = set(cited)
    keys: set[str] = set()
    phrases: set[str] = set()
    low_text = (text or "").lower()
    for fid in cited:
        fact = facts_by_id.get(fid) or {}
        if fact.get("type") in _KEY_TYPES:
            key = _title_key(fact.get("title"))
            if key and key not in roles:
                keys.add(key)
        phrase = _project_phrase(fact)
        if phrase:
            phrases.add(phrase)
    for fact in facts_by_id.values():
        phrase = _project_phrase(fact)
        if phrase and usable(fact) and phrase in low_text:
            phrases.add(phrase)
            key = _title_key(fact.get("title"))
            if key and key not in roles:
                keys.add(key)
    if not keys and not phrases:
        return []
    out: list[dict[str, Any]] = []
    for fid, fact in facts_by_id.items():
        if fid in cited_set or not usable(fact) or fact.get("type") in _ROLE_TYPES:
            continue
        key = _title_key(fact.get("title"))
        body = str(fact.get("text") or "").lower()
        if (key and key in keys and key not in roles) or any(p in body for p in phrases):
            out.append(fact)
    return out


# ---------------------------------------------------------------- dropped qualifiers

_EXPIRY_MARK_RE = re.compile(
    r"\b(?:expired|expires|expiry|lapsed|valid\s+(?:till|until|to|through)|until|not\s+renewed|"
    r"no\s+longer\s+(?:valid|active|current))\b",
    re.IGNORECASE,
)


def _cert_named(text: str, fact: dict[str, Any]) -> bool:
    title = fact.get("title")
    if not isinstance(title, str):
        return False
    words = {stem(w) for w in re.findall(r"[A-Za-z]+", title.lower()) if w not in STOPWORDS}
    line = {stem(w) for w in re.findall(r"[A-Za-z]+", (text or "").lower())}
    return bool(words) and len(words & line) >= max(2, int(0.75 * len(words) + 0.5))


def _expired(fact: dict[str, Any], today: str) -> bool:
    if fact.get("type") != "certification":
        return False
    end = fact.get("end_date")
    if isinstance(end, str) and end[:7] < today:
        return True
    return bool(re.search(r"\bexpired\b", str(fact.get("text") or ""), re.I))


def expired_qualifier_findings(
    text: str, cited: list[dict[str, Any]], related: list[dict[str, Any]], today: str
) -> list[str]:
    """A certificate line that drops 'expired' while a cited or same-certificate fact has it."""
    if _EXPIRY_MARK_RE.search(text or ""):
        return []
    for fact in [*cited, *related]:
        if not _expired(fact, today):
            continue
        if fact not in cited and not _cert_named(text, fact):
            continue
        if fact in cited and not _cert_named(text, fact):
            continue
        end = fact.get("end_date")
        if (
            isinstance(end, str)
            and end[:4] in (text or "")
            and re.search(rf"[-–]\s*(?:[A-Za-z]{{3,9}}\.?\s+)?{end[:4]}", text or "")
        ):
            continue  # "Dec 2021 - Dec 2024": the end date is stated
        where = "cited" if fact in cited else "uncited but verified"
        return [
            f"the line names a certification that {where} fact {fact.get('id')} says has expired, "
            "and does not say so"
        ]
    return []
