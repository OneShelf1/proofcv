"""Score imported facts against a fixture answer key (``expected/ground_truth.json``).

Used by ``evals/import_score.py`` and the importer tests. Pure functions.

Matching rules (one source at a time; answer-key ``link`` facts are contact data and are scored
against ``ImportResult.contact`` instead):

- Types are compatible when equal, or both in {bullet, project, award}: the answer key and the
  importers split project descriptions at different granularity.
- An imported fact and an answer-key fact state the same claim when
  1. their quotes overlap **substantially**: one is a span of the other (ignoring case,
     whitespace and edge punctuation) and the shorter covers at least 60% of the longer's
     words or has at least 4 words ("the" or "Java" matches nothing on its own), or the
     imported quote (4+ words) is a span of the answer-key text; or (role, education,
     certification, project) their titles are equal and their organisations do not differ;
  2. **and** the imported fact adds nothing: every skill it lists is a skill of the
     answer-key fact (or written in its quote), every number in its text is in the
     answer-key fact's text or quote, and at least half its words are in the answer-key
     fact's text or quote. Skill facts match on the skill name only.
- **found**: answer-key facts matched one-to-one (a maximum matching), so one imported fact
  can never count as finding several answer-key facts.
- **invented**: an imported fact that states no claim of the answer key for that source.
- **bad quote**: an imported fact whose quote is not an exact span of its source text.
- **bad metric**: an imported fact with a metric value that is not in its quote.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.importers.support import skill_supported
from app.importers.text import (
    collapse,
    metric_supported,
    quote_in,
    skill_key,
    tokens_in,
    unsupported_numbers,
)

# Verbs that claim ownership or leadership, and the stem a quote must contain to back them.
_STRONG_VERBS = {
    "led": "le(?:d|ad)", "lead": "le(?:d|ad)", "leading": "le(?:d|ad)", "headed": "head",
    "owned": "own", "owner": "own", "designed": "design", "architected": "architect",
    "spearheaded": "spearhead", "managed": "manag", "drove": "dr(?:ove|ive)",
    "founded": "found",
}  # fmt: skip
MIN_OVERLAP_WORDS = 4
MIN_OVERLAP_SHARE = 0.6

FAMILY = {"bullet": "claim", "project": "claim", "award": "claim"}


def source_of(source_file: str) -> str | None:
    """Answer-key ``source_file`` -> ImportResult.kind."""
    if source_file.endswith("old_resume.pdf"):
        return "pdf"
    if source_file.endswith("old_resume.docx"):
        return "docx"
    if "linkedin_export.zip" in source_file:
        return "linkedin"
    if source_file.endswith("braindump.txt"):
        return "braindump"
    if "/github/" in source_file:
        return "github"
    return None


def _n(text: str | None) -> str:
    return collapse(text or "").casefold().strip(" .,;:-")


def _org_n(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").casefold())


def compatible(a: str, b: str) -> bool:
    return a == b or (FAMILY.get(a) is not None and FAMILY.get(a) == FAMILY.get(b))


def _words(text: str) -> int:
    return len(re.findall(r"[a-z0-9]+", text))


def _quotes_overlap(qi: str, qe: str) -> bool:
    if not qi or not qe:
        return False
    if qi in qe:
        short, long_ = qi, qe
    elif qe in qi:
        short, long_ = qe, qi
    else:
        return False
    n_short, n_long = _words(short), _words(long_)
    return n_short >= MIN_OVERLAP_WORDS or (n_long and n_short / n_long >= MIN_OVERLAP_SHARE)


def _adds_nothing(imported: dict, expected: dict) -> bool:
    """The imported fact claims no skill, number or wording the answer-key fact lacks."""
    backing = "\n".join(
        str(expected.get(k) or "") for k in ("text", "source_quote", "title", "organization")
    )
    key_skills = ", ".join(expected.get("skills") or [])
    for skill in imported.get("skills") or []:
        if not skill_supported(skill, f"{key_skills}\n{backing}"):
            return False
    if unsupported_numbers(imported.get("text") or "", backing):
        return False
    # A stronger verb ("led", "designed", "owned") must be stated by a quote, not only by the
    # answer key's own wording ("Arjun led it" in the key's text does not let *him* lead it).
    quotes = f"{expected.get('source_quote') or ''}\n{imported.get('source_quote') or ''}".lower()
    if _n(imported.get("text")) != _n(expected.get("text")):
        for verb in re.findall(r"[a-z]+", (imported.get("text") or "").lower()):
            if verb in _STRONG_VERBS and not re.search(rf"\b{_STRONG_VERBS[verb]}", quotes):
                return False
    found, total = tokens_in(imported.get("text") or "", backing)
    return total == 0 or found * 2 >= total


def same_claim(imported: dict, expected: dict) -> bool:
    if imported.get("type") == "skill" or expected.get("type") == "skill":
        if imported.get("type") != expected.get("type"):
            return False
        return skill_key(imported.get("text") or "") in {
            skill_key(expected.get("text") or ""),
            skill_key(expected.get("source_quote") or ""),
        } and all(
            skill_key(s) == skill_key(imported.get("text") or "")
            or skill_key(s) in {skill_key(x) for x in expected.get("skills") or []}
            for s in imported.get("skills") or []
        )
    qi, qe = _n(imported.get("source_quote")), _n(expected.get("source_quote"))
    grounded = _quotes_overlap(qi, qe) or (
        _words(qi) >= MIN_OVERLAP_WORDS and qi in _n(expected.get("text"))
    )
    if not grounded and imported.get("type") in ("role", "education", "certification", "project"):
        ti, te = _n(imported.get("title")), _n(expected.get("title"))
        oi, oe = _org_n(imported.get("organization")), _org_n(expected.get("organization"))
        orgs_ok = not oi or not oe or oi in oe or oe in oi
        grounded = bool(ti and ti == te and orgs_ok)
    return grounded and _adds_nothing(imported, expected)


@dataclass
class SourceScore:
    source: str
    expected: int = 0
    found: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    invented: list[dict] = field(default_factory=list)
    bad_quote: list[dict] = field(default_factory=list)
    bad_metric: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "expected": self.expected,
            "found": len(self.found),
            "missed": len(self.missed),
            "invented": len(self.invented),
            "bad_quote": len(self.bad_quote),
            "bad_metric": len(self.bad_metric),
            "missed_ids": self.missed,
            "invented_facts": [
                {"type": f.get("type"), "text": f.get("text")} for f in self.invented
            ],
        }


def score_source(
    source: str, imported: list[dict], expected: list[dict], source_text: str
) -> SourceScore:
    """Score one source's imported facts against the answer-key facts for that source."""
    exp = [
        f
        for f in expected
        if f.get("type") != "link" and source_of(f.get("source_file", "")) == source
    ]
    score = SourceScore(source=source, expected=len(exp))
    edges = [
        [
            j
            for j, i in enumerate(imported)
            if compatible(i.get("type", ""), e["type"]) and same_claim(i, e)
        ]
        for e in exp
    ]
    # One-to-one: which answer-key facts can be found, each by a different imported fact.
    match_right = [-1] * len(imported)

    def augment(k: int, seen: list[bool]) -> bool:
        for j in edges[k]:
            if not seen[j]:
                seen[j] = True
                if match_right[j] == -1 or augment(match_right[j], seen):
                    match_right[j] = k
                    return True
        return False

    for k in range(len(exp)):
        augment(k, [False] * len(imported))
    matched = {k for k in match_right if k != -1}
    for k, e in enumerate(exp):
        (score.found if k in matched else score.missed).append(e["id"])
    for j, i in enumerate(imported):
        if not any(j in edges[k] for k in range(len(exp))):
            score.invented.append(i)
        if not quote_in(i.get("source_quote") or "", source_text):
            score.bad_quote.append(i)
        if any(
            not metric_supported(m.get("value"), m.get("unit") or "", i.get("source_quote") or "")
            for m in i.get("metrics") or []
        ):
            score.bad_metric.append(i)
    return score


def score_contact(contact, expected: dict) -> dict:
    """Which answer-key contact fields the importer found (``True``/``False`` per field)."""
    if contact is None:
        return {k: False for k in ("name", "email", "phone", "linkedin", "github")}
    links = [link.lower().rstrip("/") for link in contact.links]
    return {
        "name": bool(contact.name) and _n(contact.name) == _n(expected.get("name")),
        "email": bool(contact.email)
        and contact.email.lower() == (expected.get("email") or "").lower(),
        "phone": bool(contact.phone)
        and re.sub(r"\D", "", contact.phone) == re.sub(r"\D", "", expected.get("phone") or ""),
        "linkedin": (expected.get("linkedin") or "").lower().rstrip("/") in links,
        "github": (expected.get("github") or "").lower().rstrip("/") in links,
    }
