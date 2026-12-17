"""Words that must never appear on a resume (CLAUDE.md "Leave off" and "Never on the resume").

Kept apart from ``checks`` so the plan builder can refuse blocklisted section headings without a
circular import.
"""

from __future__ import annotations

import re

# Separator between the words of a phrase: spaces, hyphens or underscores ("Date-of-Birth").
_SEP = r"[\s_-]+"

_BLOCKLIST: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE | re.MULTILINE))
    for label, pattern in (
        (
            "CTC",
            rf"\bctc\b|\b(?:current|expected|present|last|previous){_SEP}"
            rf"(?:salary|package|compensation|pay)\b|\bsalary{_SEP}expectations?\b",
        ),
        (
            "LPA",
            rf"\blpa\b|\b(?:lakhs?|lacs?){_SEP}per{_SEP}annum\b",
        ),
        ("notice period", rf"\bnotice{_SEP}period\b|\bserving{_SEP}notice\b"),
        (
            "date of birth",
            rf"\bdate{_SEP}of{_SEP}birth\b|\bd\.?\s?o\.?\s?b\b|\bbirth(?:{_SEP})?date\b"
            rf"|\bborn{_SEP}on\b|\bborn{_SEP}in{_SEP}(?:19|20)\d{{2}}\b",
        ),
        # Parents' and guardians' names, including the "S/o" (son of) and "D/o" forms.
        (
            "father",
            r"\bfather(?:['’]?s)?\b|\b(?:mother|guardian|parent)(?:['’]?s)?\s+name\b"
            r"|\b[sd]\s?/\s?o\b",
        ),
        # Marital status and spouse's names ("W/o" = wife of, only before a name: "w/o
        # downtime" in a bullet means "without").
        (
            "marital",
            r"\bmarital\b|\b(?:husband|wife|spouse)(?:['’]?s)?\s+name\b"
            r"|\bw\s?/\s?o\s+(?-i:(?:Mr|Shri|Sri|Smt|Late)\b|[A-Z][a-z]+\s+[A-Z][a-z]+)",
        ),
        ("religion", r"\breligion\b"),
        ("gender", r"\bgender\b|\bsex\s*[:\-]"),
        ("declaration", rf"\bdeclaration\b|\bhereby{_SEP}declare\b"),
        # A photo of the candidate: a "Photo:" label, a line that is just "Photo(graph)", or a
        # passport-size photo. "detects diseases from photos" in a project bullet is not one.
        (
            "photo",
            r"\bphoto(?:graph)?\s*:|^\s*photo(?:graph)?\s*$|\bpassport[\s-]*size\b"
            r"|\bphoto(?:graph)?\s+(?:attached|enclosed|affixed)\b",
        ),
    )
)


def check_blocklist(text: str) -> list[str]:
    """Labels of blocklisted terms found in ``text`` (empty list = clean).

    Labels: CTC (also current/expected salary), LPA (also "lakhs per annum"), notice period,
    date of birth (also DOB, "born on"), father (any parent's or guardian's name, S/o, D/o),
    marital (also a spouse's name, W/o), religion, gender (also "Sex:"), declaration and photo.
    Whole words, case-insensitive; words may be joined by spaces or hyphens. "photo" is matched
    only as a candidate-photo marker (a "Photo:" label, a bare "Photo" line, "passport size").
    """
    return [label for label, pattern in _BLOCKLIST if pattern.search(text)]
