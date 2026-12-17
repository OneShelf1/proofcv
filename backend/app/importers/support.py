"""Does the source back what a proposed fact claims? Code checks beyond "the quote is real".

A quote can be a real span of the source while the fact built on it says more. These checks
compare each part of a proposed fact with its quote, or with the quote's neighbourhood (the
``window``: the quote plus a few lines either side, where a role's company and dates sit):

- skills: every skill must be written in the **quote** (spelling variants, plurals, common
  aliases and small typos allowed). A skill fact's own name likewise.
- titles: at least half the title's words near the quote, and every rank word ("Senior",
  "Lead", "Manager", ...) too.
- organisations: the organisation's distinctive first word near the quote.
- dates: the year and the month (name or number) near the quote, else the date is cleared.
- text: at least half of the fact's content words in the quote or near it.
- numbers: see :func:`app.importers.text.unsupported_numbers`; years may come from the window,
  every other number from the quote only.
"""

from __future__ import annotations

import difflib
import re

from app.importers.text import (
    MONTHS,
    backing_words,
    collapse,
    content_tokens,
    expand_abbreviations,
    term_in,
    tokens_in,
    unsupported_numbers,
    word_backed,
)

WINDOW_CHARS = 300
# A bullet, award or project needs a quote of at least 2 words and 8 letters: "a" or "the"
# backs nothing.
MIN_QUOTE_WORDS = 2
MIN_QUOTE_LETTERS = 8

_SKILL_ALIASES = [
    {"kubernetes", "k8s"},
    {"microsoftoffice", "msoffice"},
    {"javascript", "js"},
    {"typescript", "ts"},
    {"postgresql", "postgres"},
    {"golang", "go"},
    {"machinelearning", "ml"},
    {"artificialintelligence", "ai"},
    {"naturallanguageprocessing", "nlp"},
    {"amazonwebservices", "aws"},
    {"googlecloudplatform", "gcp", "googlecloud"},
    {"microsoftazure", "azure"},
    {"restapis", "restapi", "rest"},
]
# Words a skill name may carry that the source need not repeat ("Oracle Database" for "Oracle").
_GENERIC_SKILL_WORDS = {"database", "db", "framework", "language", "programming", "library"}
_RANK_WORDS = {
    "senior", "sr", "lead", "principal", "staff", "head", "chief", "director", "manager",
    "vp", "vice", "president", "architect", "avp", "founder", "cto", "ceo",
}  # fmt: skip
_ORG_GENERIC = {
    "the", "pvt", "private", "ltd", "limited", "llp", "inc", "corp", "corporation", "company",
    "technologies", "technology", "tech", "solutions", "services", "systems", "software",
    "labs", "lab", "india", "global", "consulting", "infotech", "centre", "center", "group",
    "university", "college", "institute", "school", "of", "and", "academy", "learning",
}  # fmt: skip


def window(quote: str, source: str, width: int = WINDOW_CHARS) -> str:
    """The quote with ``width`` characters of the source either side (collapsed whitespace).

    Every occurrence of the quote is included. Returns the quote alone if it is not found.
    """
    q, s = collapse(quote), collapse(source)
    if not q:
        return ""
    parts = []
    start = s.find(q)
    while start >= 0 and len(parts) < 5:
        parts.append(s[max(0, start - width) : start + len(q) + width])
        start = s.find(q, start + 1)
    return " … ".join(parts) or q


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9+#]", "", text.lower())


def _skill_keys(skill: str) -> set[str]:
    base = [t for t in re.split(r"[\s/]+", skill.strip()) if t]
    trimmed = [t for t in base if t.lower() not in _GENERIC_SKILL_WORDS] or base
    keys = {_key(" ".join(base)), _key(" ".join(trimmed))}
    for k in list(keys):
        if k.endswith("js") and len(k) > 4:
            keys.add(k[:-2])  # "Express.js" / "Express"
        if k.endswith("s") and len(k) > 4:
            keys.add(k[:-1])  # "Webhooks" / "webhook"
    for group in _SKILL_ALIASES:
        if keys & group:
            keys |= group
    return {k for k in keys if k}


def skill_supported(skill: str, text: str) -> bool:
    """True if ``skill`` is written in ``text`` (case, spacing, ".js", plural "s", known
    aliases such as "k8s", and a one-letter typo in a long name are allowed)."""
    if not skill or not skill.strip() or not text:
        return False
    if term_in(skill, text) or term_in(skill, expand_abbreviations(text)):
        return True
    keys = _skill_keys(skill)
    tokens = [_key(t) for t in re.findall(r"[A-Za-z0-9+#.]+", text)]
    tokens = [t for t in tokens if t]
    for n in (1, 2, 3):
        for i in range(len(tokens) - n + 1):
            joined = "".join(tokens[i : i + n])
            variants = {joined, joined[:-1] if joined.endswith("s") else joined}
            if joined.endswith("js"):
                variants.add(joined[:-2])
            if variants & keys:
                return True
            if n == 1 and len(joined) >= 7:
                for k in keys:  # a small typo in a long name: "Hibernet" for "Hibernate"
                    if (
                        len(k) >= 7
                        and k[:2] == joined[:2]
                        and difflib.SequenceMatcher(None, k, joined).ratio() >= 0.8
                    ):
                        return True
    return False


def skill_name(fact_text: str) -> str:
    """The skill a skill/language fact names: its text before any "(", ":", "," or " - "."""
    return re.split(r"\s*(?:\(|:|,|;|\s-\s|\s–\s)", fact_text.strip(), maxsplit=1)[0].strip()


def title_supported(title: str, backing: str) -> bool:
    """At least half the title's words, and every rank word in it, are in ``backing``."""
    found, total = tokens_in(title, backing)
    if total and found * 2 < total:
        return False
    words = backing_words(backing)
    return all(
        word_backed(rank, words)
        for rank in (t for t in content_tokens(expand_abbreviations(title)) if t in _RANK_WORDS)
    )


def org_supported(org: str, backing: str) -> bool:
    """The organisation's first distinctive word is near the quote (or every word, if none)."""
    words = [w for w in re.findall(r"[A-Za-z0-9&]+", org) if w]
    distinctive = [w for w in words if w.lower() not in _ORG_GENERIC and len(w) >= 2]
    probe = distinctive[:1] or words
    return bool(probe) and all(term_in(w, backing) for w in probe)


_MONTH_NAMES = {}
for _name, _num in MONTHS.items():
    _MONTH_NAMES.setdefault(_num, []).append(_name)


def date_supported(date: str, backing: str) -> bool:
    """``YYYY-MM`` is backed when the year and that month (name or number) sit together."""
    m = re.fullmatch(r"(\d{4})-(\d{2})", date or "")
    if not m:
        return False
    year, month = m.group(1), int(m.group(2))
    names = "|".join(_MONTH_NAMES.get(month, []))
    short = year[2:]
    patterns = [
        rf"(?i)\b(?:{names})[a-z]*\.?,?\s*'?(?:{year}|{short})\b",
        rf"(?<!\d)0?{month}\s*[/.-]\s*{year}\b",
        rf"\b{year}\s*[/.-]\s*0?{month}(?!\d)",
    ]
    return any(re.search(p, backing) for p in patterns)


def text_supported(text: str, backing: str) -> bool:
    """At least half of the text's content words (outside brackets) are in ``backing``."""
    found, total = tokens_in(re.sub(r"\([^)]*\)", " ", text), backing)
    return total == 0 or found * 2 >= total


def unsupported_text_numbers(text: str, quote: str, source: str) -> list[float]:
    """Numbers in ``text`` that ``quote`` does not back.

    A year (1950-2099) that the quote lacks is still accepted when the source states it
    elsewhere (a resume dated "March 2022"); a year the source never states is not.
    """
    out = []
    for n in unsupported_numbers(text, quote):
        if (
            1950 <= n <= 2099
            and float(n).is_integer()
            and not unsupported_numbers(str(int(n)), source)
        ):
            continue
        out.append(n)
    return out


def quote_too_short(quote: str) -> bool:
    words = re.findall(r"[A-Za-z0-9]+", quote or "")
    return len(words) < MIN_QUOTE_WORDS or sum(len(w) for w in words) < MIN_QUOTE_LETTERS


__all__ = [
    "MIN_QUOTE_LETTERS",
    "MIN_QUOTE_WORDS",
    "WINDOW_CHARS",
    "date_supported",
    "org_supported",
    "quote_too_short",
    "skill_name",
    "skill_supported",
    "text_supported",
    "title_supported",
    "unsupported_text_numbers",
    "window",
]
