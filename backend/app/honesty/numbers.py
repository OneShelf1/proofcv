"""Find every number in a line and normalise it, so "1,200", "1200" and "1.2k" compare equal.

Handled forms: Indian and Western digit grouping (1,20,000 / 120,000), decimals, ``k``,
hundred, thousand, lakh, crore, million, billion scales, number words one to ninety-nine
(hyphenated compounds such as "twenty-five" included, plus "dozen"), ordinal words first to
tenth, percentages, ranges ("800-300 ms" gives 800 and 300), year ranges ("2023-24" gives 2023
and 2024), fiscal years ("FY24" gives 2023 and 2024) and percentiles ("p95" gives 95). Digits
glued to letters (EC2, S3, MobileNetV2, Q3) are part of a name, not a number.

Besides plain numbers, a line can claim a quantity without stating one. :func:`extract_claims`
also finds:

- vague scale words: "hundreds", "thousands", "lakhs", "millions", "crores", "dozens" ...;
- multipliers: "3x", "x3", "2-fold", "doubled", "tripled", "halved", "half", "twice";
- absolutes: "zero"/"none" and "all"/"every"/"entire"/"full"/"complete".

A percentage is marked as one, so a bullet's "40%" is only backed by a percentage in a fact,
never by "40 minutes".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_SCALES: dict[str, float] = {
    "k": 1e3,
    "hundred": 1e2,
    "thousand": 1e3,
    "lakh": 1e5,
    "lakhs": 1e5,
    "lac": 1e5,
    "lacs": 1e5,
    "lpa": 1e5,
    "crore": 1e7,
    "crores": 1e7,
    "cr": 1e7,
    "million": 1e6,
    "millions": 1e6,
    "mn": 1e6,
    "billion": 1e9,
    "bn": 1e9,
}
_SCALE_ALT = "|".join(sorted(_SCALES, key=len, reverse=True))

_UNITS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
_TEENS: dict[str, int] = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS: dict[str, int] = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_WORD_NUMBERS: dict[str, int] = {**_UNITS, **_TEENS, **_TENS, "hundred": 100, "dozen": 12}
_ORDINALS: dict[str, int] = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}

_DIGITS_RE = re.compile(
    r"(?<![A-Za-z0-9])(?<!\d\.)"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?![\d])|\d+(?:\.\d+)?)"
    r"(?P<plus>\+)?"
    rf"(?:\s?(?P<scale>(?i:{_SCALE_ALT}))(?![A-Za-z])|(?P<mega>M)(?![A-Za-z]))?"
)
_COMPOUND = "(?:" + "|".join(_TENS) + ")[-\\s](?:" + "|".join(_UNITS) + ")"
_WORDS_RE = re.compile(
    r"(?<![A-Za-z-])(?P<word>(?i:" + _COMPOUND + "|" + "|".join(_WORD_NUMBERS) + r"))"
    r"(?![A-Za-z])"
    rf"(?:\s(?P<scale>(?i:{_SCALE_ALT}))(?![A-Za-z]))?"
)
_ORDINAL_RE = re.compile(r"(?<![A-Za-z-])(?P<word>(?i:" + "|".join(_ORDINALS) + r"))(?![A-Za-z])")
_PERCENTILE_RE = re.compile(r"(?<![A-Za-z0-9])[pP](?P<num>\d{2,3})(?![A-Za-z0-9])")
_FY_SHORT_RE = re.compile(r"(?<![A-Za-z0-9])FY\s?['’]?(?P<yy>\d{2})(?!\d)", re.IGNORECASE)
_YEAR_RANGE_RE = re.compile(r"(?P<first>(?:19|20)\d{2})\s*[-–/]\s*(?P<yy>\d{2})(?!\d)")
_PERCENT_AFTER_RE = re.compile(r"\s?(?:%|percent(?!ile)\b|per\s?cent\b)", re.IGNORECASE)
_RANGE_JOIN_RE = re.compile(r"\s*(?:-|–|to|and)\s*", re.IGNORECASE)

# Vague scale words: "thousands of users", "millions of requests".
_VAGUE_WORDS: dict[str, tuple[str, float]] = {
    "tens": ("tens", 10),
    "dozens": ("dozens", 12),
    "hundreds": ("hundreds", 1e2),
    "thousands": ("thousands", 1e3),
    "lakhs": ("lakhs", 1e5),
    "lacs": ("lakhs", 1e5),
    "millions": ("millions", 1e6),
    "crores": ("crores", 1e7),
    "billions": ("billions", 1e9),
}
_VAGUE_RE = re.compile(r"(?<![A-Za-z-])(?P<word>(?i:" + "|".join(_VAGUE_WORDS) + r"))(?![A-Za-z])")
_NUMBER_BEFORE_RE = re.compile(
    r"(?:\d|\b(?:" + "|".join(_WORD_NUMBERS) + r"|few|several|many|some))\s*$", re.IGNORECASE
)

# Multipliers: "3x", "x3", "2-fold", "doubled", "halved".
_MULT_DIGIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])(?P<a>\d+(?:\.\d+)?)\s?[x×](?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])[x×](?P<b>\d+(?:\.\d+)?)(?![A-Za-z0-9.])"
    r"|(?<![A-Za-z0-9.])(?P<c>\d+(?:\.\d+)?)[-\s]?fold\b",
    re.IGNORECASE,
)
_MULT_WORDS: dict[str, float] = {
    "double": 2,
    "doubled": 2,
    "doubles": 2,
    "doubling": 2,
    "twice": 2,
    "twofold": 2,
    "two-fold": 2,
    "triple": 3,
    "tripled": 3,
    "triples": 3,
    "tripling": 3,
    "thrice": 3,
    "threefold": 3,
    "three-fold": 3,
    "quadruple": 4,
    "quadrupled": 4,
    "quadrupling": 4,
    "fourfold": 4,
    "four-fold": 4,
    "tenfold": 10,
    "ten-fold": 10,
    "half": 0.5,
    "halved": 0.5,
    "halves": 0.5,
    "halving": 0.5,
}
_MULT_WORD_RE = re.compile(
    r"(?<![A-Za-z-])(?P<word>(?i:"
    + "|".join(sorted(_MULT_WORDS, key=len, reverse=True))
    + r"))(?![A-Za-z-])"
)

# Absolute claims: "zero bugs", "all services", "full coverage".
_ABSOLUTES: dict[str, str] = {
    "zero": "zero",
    "none": "zero",
    "nil": "zero",
    "all": "all",
    "every": "all",
    "entire": "all",
    "entirely": "all",
    "full": "all",
    "fully": "all",
    "complete": "all",
    "completely": "all",
}
_ABSOLUTE_RE = re.compile(
    r"(?<![A-Za-z0-9-])(?P<word>(?i:" + "|".join(_ABSOLUTES) + r"))(?![A-Za-z0-9-])"
)


@dataclass(frozen=True)
class Number:
    value: float
    raw: str
    start: int
    percent: bool = False


@dataclass(frozen=True)
class Claim:
    """A quantity stated without a plain number: kind is vague, multiplier or absolute."""

    kind: str
    key: str
    value: float
    raw: str
    start: int


@dataclass
class FactQuantities:
    """Everything a set of facts states about quantities, for comparison with a line."""

    values: set[float] = field(default_factory=set)
    percents: set[float] = field(default_factory=set)
    sizes: set[float] = field(default_factory=set)  # plain counts and amounts, years left out
    # (value, stems of the next words): "140 profiles screened" -> (140, {profile, screened})
    sized_nouns: list[tuple[float, frozenset[str]]] = field(default_factory=list)
    vague: set[str] = field(default_factory=set)
    multipliers: set[float] = field(default_factory=set)
    absolutes: set[str] = field(default_factory=set)


def _norm(value: float) -> float:
    return round(float(value), 6)


def _word_value(word: str) -> int:
    low = word.lower()
    m = re.fullmatch(r"([a-z]+)[-\s]([a-z]+)", low)
    if m and m.group(1) in _TENS and m.group(2) in _UNITS:
        return _TENS[m.group(1)] + _UNITS[m.group(2)]
    return _WORD_NUMBERS[low]


def extract_numbers(text: str) -> list[Number]:
    """Every number stated in ``text``, scaled to its plain value."""
    text = text or ""
    found: list[Number] = []

    short_years: dict[int, int] = {}
    for m in _YEAR_RANGE_RE.finditer(text):
        first = int(m.group("first"))
        yy = int(m.group("yy"))
        if yy > first % 100:
            short_years[m.start("yy")] = (first // 100) * 100 + yy

    for m in _DIGITS_RE.finditer(text):
        raw = m.group("num")
        value = float(raw.replace(",", ""))
        if m.start("num") in short_years:
            value = float(short_years[m.start("num")])
        scale = m.group("scale")
        if scale:
            value *= _SCALES[scale.lower()]
        elif m.group("mega"):
            value *= 1e6
        percent = bool(_PERCENT_AFTER_RE.match(text, m.end()))
        found.append(Number(_norm(value), m.group(0).strip(), m.start(), percent))

    for m in _WORDS_RE.finditer(text):
        word = m.group("word").lower()
        after = text[m.end("word") : m.end("word") + 12].lower()
        before = text[max(0, m.start() - 6) : m.start()].lower()
        if word == "one" and (
            re.match(r"\s+(of|another|more)\b|-(time|on-one|off|stop)", after)
            or re.search(r"\b(no|any|every|some)\s+$", before)
        ):
            continue
        value = float(_word_value(word))
        scale = m.group("scale")
        if scale:
            value *= _SCALES[scale.lower()]
        percent = bool(_PERCENT_AFTER_RE.match(text, m.end()))
        found.append(Number(_norm(value), m.group(0), m.start(), percent))

    for m in _ORDINAL_RE.finditer(text):
        word = m.group("word").lower()
        before = text[max(0, m.start() - 8) : m.start()].lower()
        # "per second", "a second", "every second": time, not an ordinal.
        if word == "second" and re.search(r"\b(per|a|each|every|one|1|milli|micro)\s*$", before):
            continue
        found.append(Number(_norm(_ORDINALS[word]), m.group(0), m.start()))

    for m in _PERCENTILE_RE.finditer(text):
        found.append(Number(_norm(float(m.group("num"))), m.group(0), m.start()))

    for m in _FY_SHORT_RE.finditer(text):
        end_year = 2000 + int(m.group("yy"))
        found.append(Number(_norm(end_year - 1), m.group(0), m.start()))
        found.append(Number(_norm(end_year), m.group(0), m.start()))

    found.sort(key=lambda n: n.start)
    # "45 to 70%", "30-40%": the first number of a percentage range is a percentage too.
    for i in range(len(found) - 2, -1, -1):
        nxt = found[i + 1]
        cur = found[i]
        if nxt.percent and not cur.percent:
            gap = text[cur.start + len(cur.raw) : nxt.start]
            if _RANGE_JOIN_RE.fullmatch(gap):
                found[i] = Number(cur.value, cur.raw, cur.start, True)
    return found


def extract_claims(text: str) -> list[Claim]:
    """Quantities stated without a plain number: vague scales, multipliers and absolutes."""
    text = text or ""
    out: list[Claim] = []
    consumed: set[int] = set()
    for m in _VAGUE_RE.finditer(text):
        if m.start() in consumed:
            continue
        if _NUMBER_BEFORE_RE.search(text[: m.start()]) and not re.search(
            r"\b(?:few|several|many|some)\s*$", text[: m.start()], re.IGNORECASE
        ):
            continue  # "2 lakhs" is a plain number, already extracted
        key, scale = _VAGUE_WORDS[m.group("word").lower()]
        raw = m.group(0)
        # "hundreds of crores", "tens of thousands": one claim, scales multiplied.
        of_scale = re.match(
            r"\s+of\s+(?P<s>(?i:" + _SCALE_ALT + r"|" + "|".join(_VAGUE_WORDS) + r"))(?![A-Za-z])",
            text[m.end() :],
        )
        if of_scale:
            word = of_scale.group("s").lower()
            factor = _VAGUE_WORDS[word][1] if word in _VAGUE_WORDS else _SCALES[word]
            scale *= factor
            raw = text[m.start() : m.end() + of_scale.end()]
            consumed.add(m.end() + of_scale.start("s"))
        out.append(Claim("vague", key, scale, raw, m.start()))
    for m in _MULT_DIGIT_RE.finditer(text):
        raw = m.group("a") or m.group("b") or m.group("c")
        value = _norm(float(raw))
        out.append(Claim("multiplier", f"{value:g}x", value, m.group(0), m.start()))
    for m in _MULT_WORD_RE.finditer(text):
        value = _norm(_MULT_WORDS[m.group("word").lower()])
        out.append(Claim("multiplier", f"{value:g}x", value, m.group(0), m.start()))
    for m in _ABSOLUTE_RE.finditer(text):
        word = m.group("word").lower()
        before = text[max(0, m.start() - 10) : m.start()].lower()
        after = text[m.end() : m.end() + 8].lower()
        # "11 people in all" means "in total"; "not all", "at all" are not claims.
        if word == "all" and (
            re.search(r"\b(in|not|at|of)\s+$", before) or re.match(r"\s+(the\s+)?(?:time)\b", after)
        ):
            continue
        family = _ABSOLUTES[word]
        out.append(Claim("absolute", family, 0.0 if family == "zero" else 1.0, word, m.start()))
    out.sort(key=lambda c: c.start)
    return out


def _metric_values(metric: Any) -> tuple[set[float], bool]:
    """The values a metric states (scaled by a scale word in its unit) and if it is a percent."""
    if not isinstance(metric, dict):
        return set(), False
    value = metric.get("value")
    if not isinstance(value, int | float) or isinstance(value, bool):
        return set(), False
    unit = str(metric.get("unit") or "").lower()
    percent = "%" in unit or bool(re.search(r"\bper\s?cent(?:age)?\b", unit))
    scaled = [
        _norm(value * factor) for word, factor in _SCALES.items() if re.search(rf"\b{word}\b", unit)
    ]
    return set(scaled) if scaled else {_norm(value)}, percent


def _year_like(number: Number) -> bool:
    return bool(
        re.fullmatch(r"(?:19|20)\d{2}", number.raw.strip())
    ) or number.raw.upper().startswith("FY")


def _stem(word: str) -> str:
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _next_words(text: str, number: Number, count: int = 3) -> frozenset[str]:
    after = text[number.start + len(number.raw) :]
    return frozenset(_stem(w) for w in re.findall(r"[A-Za-z]+", after)[:count])


_FILLER = frozenset(
    ("a", "an", "the", "of", "per", "in", "on", "for", "to", "and", "with", "by", "from", "at")
    + ("daily", "monthly", "active", "new")
)


def _vague_nouns(text: str, claim: Claim) -> frozenset[str] | None:
    """What a vague scale counts: "thousands of daily users" -> {"user"}; None without "of"."""
    m = re.match(r"\s+of\s+(?P<rest>.*)", text[claim.start + len(claim.raw) :])
    if not m:
        return None
    words = [_stem(w) for w in re.findall(r"[A-Za-z]+", m.group("rest"))[:3]]
    nouns = frozenset(w for w in words[:2] if w not in _FILLER)
    return nouns or None


def fact_quantities(facts: list[dict[str, Any]]) -> FactQuantities:
    """Every quantity the facts state: numbers (text, metrics, date years) and claims."""
    q = FactQuantities()
    for fact in facts:
        for fld in ("text", "title", "organization"):
            text = fact.get(fld)
            if not isinstance(text, str):
                continue
            for number in extract_numbers(text):
                q.values.add(number.value)
                if number.percent:
                    q.percents.add(number.value)
                elif not _year_like(number):
                    q.sizes.add(number.value)
                    q.sized_nouns.append((number.value, _next_words(text, number)))
            for claim in extract_claims(text):
                if claim.kind == "vague":
                    q.vague.add(claim.key)
                elif claim.kind == "multiplier":
                    q.multipliers.add(claim.value)
                else:
                    q.absolutes.add(claim.key)
        for metric in fact.get("metrics") or []:
            values, percent = _metric_values(metric)
            q.values |= values
            (q.percents if percent else q.sizes).update(values)
            if not percent:
                unit_words = frozenset(
                    _stem(w)
                    for w in re.findall(r"[A-Za-z]+", str(metric.get("unit") or ""))
                    if w.lower() not in _SCALES
                )
                q.sized_nouns.extend((v, unit_words) for v in values)
        # Only the year of a date: a month number (1-12) must never back a count.
        for fld in ("start_date", "end_date"):
            date = fact.get(fld)
            if isinstance(date, str):
                m = re.match(r"^(\d{4})", date)
                if m:
                    q.values.add(_norm(int(m.group(1))))
    return q


def fact_numbers(fact: dict[str, Any]) -> set[float]:
    """Every number a fact states: its text, its metrics (scaled by unit) and its date years."""
    return set(fact_quantities([fact]).values)


def unsupported_numbers(text: str, facts: list[dict[str, Any]]) -> list[str]:
    """Raw forms of every number or quantity claim in ``text`` the cited facts do not back."""
    q = fact_quantities(facts)
    out: list[str] = []
    seen: set[tuple[float, bool]] = set()
    for number in extract_numbers(text):
        key = (number.value, number.percent)
        if key in seen:
            continue
        ok = number.value in q.percents if number.percent else number.value in q.values
        if not ok:
            seen.add(key)
            out.append(number.raw + ("" if not number.percent or "%" in number.raw else "%"))
    for claim in extract_claims(text):
        if claim.kind == "vague":
            nouns = _vague_nouns(text, claim)
            big = [(v, words) for v, words in q.sized_nouns if v >= 2 * claim.value]
            if nouns is not None:
                # "dozens of engineers" needs a big enough count of engineers, not of profiles.
                big = [(v, words) for v, words in big if nouns & words]
            ok = claim.key in q.vague or bool(big)
        elif claim.kind == "multiplier":
            ok = claim.value in q.multipliers
            ok = ok or (claim.value == 0.5 and 50 in q.percents)
            ok = ok or (claim.value >= 2 and _norm((claim.value - 1) * 100) in q.percents)
        else:
            ok = claim.key in q.absolutes or (claim.key == "all" and 100 in q.percents)
            ok = ok or (claim.key == "zero" and 0 in q.values)
        if not ok:
            out.append(claim.raw)
    return out
