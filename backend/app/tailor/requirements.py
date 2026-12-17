"""Job requirements, which of them the verified profile holds, gaps and keyword coverage.

Everything here is code: the AI's own coverage and gaps are never taken on trust. A requirement
is *held* only when it matches a verified skill (a skill fact, or a skill listed on a verified,
resume-visible fact), using the honesty module's skill vocabulary so "Postgres" and
"PostgreSQL" compare equal and a verified "Spring Boot" backs "Java" (``IMPLIES``).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.domain import AIOutputInvalid, AIUnavailable
from app.honesty.skills import _ALIAS_TO_KEY, expand, find_skills, normalise_name, skill_keys

logger = logging.getLogger("proofcv.tailor.requirements")

SENIORITIES = frozenset(
    {"intern", "fresher", "junior", "mid", "senior", "lead", "manager", "director", "unknown"}
)
AUDIENCE_HINTS = frozenset({"startup", "gcc", "mnc", "government", "unknown"})

_NICE_MARKERS = re.compile(
    r"\b(?:good to have|nice to have|nice-to-have|good-to-have|preferred|preferably|is a plus|"
    r"a plus|bonus|desirable|optional|added advantage)\b",
    re.I,
)
_MUST_MARKERS = re.compile(
    r"\b(?:must have|must-have|required|requirements|mandatory|essential|what we are looking for|"
    r"you have|you bring|qualifications|skills needed|we need)\b",
    re.I,
)


@dataclass
class Requirements:
    must_have: list[str]
    nice_to_have: list[str]
    seniority: str = "unknown"
    audience_hint: str = "unknown"
    source: str = "code"  # "ai" or "code"
    notes: list[str] = field(default_factory=list)

    @property
    def all(self) -> list[str]:
        return self.must_have + self.nice_to_have

    def as_dict(self) -> dict[str, Any]:
        return {
            "must_have": list(self.must_have),
            "nice_to_have": list(self.nice_to_have),
            "seniority": self.seniority,
            "audience_hint": self.audience_hint,
        }


# --------------------------------------------------------------------------- text helpers


def normalise_job_text(text: str) -> str:
    """NFKC, unified line ends, trailing spaces and runs of blank lines removed, trimmed.

    Its SHA-256 is the pasted job's identity (``job_ref.description_sha256``).
    """
    text = unicodedata.normalize("NFKC", text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t\f\v]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if not line and (not out or not out[-1]):
            continue
        out.append(line)
    return "\n".join(out).strip()


def _dedupe(items: Iterable[str], *, exclude: Iterable[str] = ()) -> list[str]:
    seen = {requirement_key(x) for x in exclude}
    out: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            continue
        item = re.sub(r"\s+", " ", item).strip()
        key = requirement_key(item)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def requirement_key(item: str) -> str:
    """A stable comparison key: the vocabulary key for a pure alias, else the normalised name."""
    whole = re.sub(r"\s+", " ", item.strip()).lower()
    return _ALIAS_TO_KEY.get(whole) or normalise_name(item)


# --------------------------------------------------------------------------- extraction by code


def _seniority(title: str, text: str, years: tuple[int, int | None] | None) -> str:
    head = f"{title} ".lower()
    for word, level in (
        ("intern", "intern"),
        ("trainee", "fresher"),
        ("graduate", "fresher"),
        ("director", "director"),
        ("head of", "director"),
        ("manager", "manager"),
        ("lead", "lead"),
        ("principal", "lead"),
        ("staff", "senior"),
        ("senior", "senior"),
        ("sr.", "senior"),
        ("junior", "junior"),
        ("jr.", "junior"),
    ):
        if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", head):
            return level
    if re.search(r"\bfreshers?\b", text, re.I):
        return "fresher"
    if years is not None:
        low = years[0]
        if low <= 1:
            return "fresher" if low == 0 else "junior"
        if low <= 4:
            return "mid"
        return "senior"
    return "unknown"


def _years(text: str) -> tuple[int, int | None] | None:
    match = re.search(r"\b(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*\+?\s*(?:years|yrs)\b", text, re.I)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = re.search(r"\b(\d{1,2})\s*\+?\s*(?:years|yrs)\b", text, re.I)
    if match:
        return int(match.group(1)), None
    return None


def _audience_hint(text: str) -> str:
    folded = text.lower()
    if re.search(r"\b(?:gcc|global capability|global in-house|capability cent(?:re|er))\b", folded):
        return "gcc"
    if re.search(r"\b(?:psu|public sector|government|govt\.?|ministry)\b", folded):
        return "government"
    if re.search(r"\bstart-?up\b|\bseries [a-e]\b|\bseed[- ]stage\b|\bfounding\b", folded):
        return "startup"
    if re.search(r"\b(?:mnc|multinational|fortune 500)\b", folded):
        return "mnc"
    return "unknown"


def extract_requirements(text: str, *, title: str = "") -> Requirements:
    """Requirements of a pasted ad by keyword matching (the AI_PROVIDER=none path).

    Skills are found with the honesty skill vocabulary, in the ad's own spelling. A skill
    mentioned under a "good to have" / "preferred" heading, or in a sentence that says so,
    is nice-to-have; any other mention makes it a must-have.
    """
    must: dict[str, str] = {}
    nice: dict[str, str] = {}
    mode = "must"
    for raw in re.split(r"\n|(?<=[.;])\s+", text or ""):
        line = raw.strip()
        if not line:
            continue
        nice_here = bool(_NICE_MARKERS.search(line))
        must_here = bool(_MUST_MARKERS.search(line))
        mentions = find_skills(line)
        # A heading-like line ("Good to have:") also sets the bucket for the lines below it.
        heading = not mentions or line.endswith(":")
        if nice_here and not must_here:
            bucket_nice = True
            mode = "nice" if heading else mode
        elif must_here and not nice_here:
            bucket_nice = False
            mode = "must" if heading else mode
        else:
            bucket_nice = mode == "nice"
        for mention in mentions:
            if bucket_nice:
                if mention.key not in must:
                    nice.setdefault(mention.key, mention.text)
            else:
                must.setdefault(mention.key, mention.text)
                nice.pop(mention.key, None)
    years = _years(text or "")
    if not title:  # a pasted ad usually opens with the job title
        title = next((line for line in (text or "").splitlines() if line.strip()), "")[:120]
    return Requirements(
        must_have=list(must.values()),
        nice_to_have=list(nice.values()),
        seniority=_seniority(title, text or "", years),
        audience_hint=_audience_hint(text or ""),
        source="code",
    )


def _ai_requirements(provider: Any, job_text: str) -> dict[str, Any] | None:
    """``provider.job_requirements`` or None when AI is off, down or returned bad output."""
    if provider is None or getattr(provider, "name", None) == "none":
        return None
    try:
        data = provider.job_requirements(job_text)
    except (AIUnavailable, AIOutputInvalid) as exc:
        logger.info("job requirements by code: %s", type(exc).__name__)
        return None
    if not isinstance(data, dict):
        return None
    return data


def resolve_requirements(job: dict[str, Any], provider: Any) -> Requirements:
    """Requirements for a job dict (``text``, ``title``, optional JobPulse skill lists).

    A JobPulse job's ``must_have_skills`` / ``nice_to_have_skills`` are authoritative. With an
    AI provider, its job_requirements output adds what the lists miss; without one (or when it
    fails), a pasted ad is read by :func:`extract_requirements`.
    """
    listed_must = [s for s in job.get("must_have_skills") or [] if isinstance(s, str)]
    listed_nice = [s for s in job.get("nice_to_have_skills") or [] if isinstance(s, str)]
    from_jobpulse = job.get("source") == "jobpulse"
    text = job.get("text") or ""
    title = job.get("title") or ""
    code = extract_requirements(text, title=title)

    ai = _ai_requirements(provider, f"{title}\n\n{text}".strip() if title else text)
    if ai is not None:
        ai_must = [s for s in ai.get("must_have") or [] if isinstance(s, str)]
        ai_nice = [s for s in ai.get("nice_to_have") or [] if isinstance(s, str)]
        must = _dedupe(listed_must + ai_must)
        nice = _dedupe(listed_nice + ai_nice, exclude=must)
        seniority = ai.get("seniority") if ai.get("seniority") in SENIORITIES else code.seniority
        hint = ai.get("audience_hint")
        hint = hint if hint in AUDIENCE_HINTS else code.audience_hint
        return Requirements(must, nice, seniority, hint, source="ai")

    if from_jobpulse:
        must = _dedupe(listed_must)
        nice = _dedupe(listed_nice, exclude=must)
    else:
        must = _dedupe(code.must_have)
        nice = _dedupe(code.nice_to_have, exclude=must)
    company_type = (job.get("company_type") or "").lower()
    hint = company_type if company_type in AUDIENCE_HINTS else code.audience_hint
    return Requirements(must, nice, code.seniority, hint, source="code")


# --------------------------------------------------------------------------- held, gaps, coverage


def _pure_alias_key(name: str) -> str | None:
    return _ALIAS_TO_KEY.get(re.sub(r"\s+", " ", name.strip()).lower())


@dataclass(frozen=True)
class SkillIndex:
    """The verified skills of a profile, for matching requirements."""

    names: frozenset[str]
    keys: frozenset[str]  # vocabulary keys and normalised names, expanded with IMPLIES
    plain: frozenset[str]  # normalised names, not expanded

    @classmethod
    def of(cls, verified_skill_names: Iterable[str]) -> SkillIndex:
        names = frozenset(n for n in verified_skill_names if isinstance(n, str) and n.strip())
        return cls(
            names=names,
            keys=frozenset(expand(skill_keys(names))),
            plain=frozenset(normalise_name(n) for n in names),
        )


# Words that do not change what a requirement asks for ("experience with Kafka" = "Kafka").
_GENERIC_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "or",
        "of",
        "in",
        "on",
        "with",
        "the",
        "using",
        "for",
        "to",
        "plus",
        "is",
        "are",
        "be",
        "strong",
        "good",
        "solid",
        "working",
        "sound",
        "basic",
        "basics",
        "hands",
        "hands-on",
        "knowledge",
        "experience",
        "experienced",
        "understanding",
        "exposure",
        "skills",
        "skill",
        "proficiency",
        "proficient",
        "familiarity",
        "familiar",
        "tools",
        "tool",
        "framework",
        "frameworks",
        "integration",
        "integrations",
        "development",
        "developing",
        "years",
        "year",
        "yrs",
        "etc",
    ]
)


@dataclass(frozen=True)
class RequirementShape:
    keys: tuple[str, ...]  # vocabulary skill keys named in the requirement
    any_of: bool  # "Agile/Scrum", "Java or Go": one key is enough
    phrase: bool  # more than a skill list ("AWS Certified Solutions Architect", "CKA")
    parts: tuple[str, ...]  # "/" or "or" alternatives, generic words removed


def _meaningful(text: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#.]*", text)
    return [w for w in words if len(w) > 1 and w.lower().strip(".") not in _GENERIC_WORDS]


def requirement_shape(requirement: str) -> RequirementShape:
    mentions = find_skills(requirement, skill_context=True)
    keys: list[str] = []
    for mention in mentions:
        if mention.key not in keys:
            keys.append(mention.key)
    residual = requirement
    for mention in sorted(mentions, key=lambda m: -m.start):
        residual = residual[: mention.start] + " " + residual[mention.end :]
    phrase = not keys or bool(_meaningful(residual))
    parts = []
    for part in re.split(r"/|\bor\b|\|", requirement, flags=re.I):
        words = _meaningful(part)
        if words:
            parts.append(" ".join(words))
    any_of = bool(re.search(r"/|\bor\b|\|", requirement, re.I))
    return RequirementShape(tuple(keys), any_of, phrase, tuple(parts))


def requirement_parts(requirement: str) -> tuple[list[str], bool]:
    """(vocabulary keys in a skill requirement, any_of); no keys for a phrase requirement."""
    shape = requirement_shape(requirement)
    return ([] if shape.phrase else list(shape.keys)), shape.any_of


def is_held(requirement: str, skills: SkillIndex) -> bool:
    """Whether a verified skill backs the requirement.

    A skill requirement ("Java", "Agile/Scrum") is matched by vocabulary key; a phrase
    requirement ("AWS Certified Solutions Architect", "Stakeholder Management") only by a
    verified skill of that name (or of one of its "/" alternatives).
    """
    shape = requirement_shape(requirement)
    if not shape.phrase:
        hits = [key in skills.keys for key in shape.keys]
        return any(hits) if shape.any_of else all(hits)
    names = {normalise_name(requirement)}
    if shape.any_of:
        names |= {normalise_name(part) for part in shape.parts}
    return bool(names & skills.plain)


def unheld_keys(requirement: str, skills: SkillIndex) -> list[str]:
    """The vocabulary keys of a requirement that no verified skill backs."""
    return [key for key in requirement_shape(requirement).keys if key not in skills.keys]


def compute_gaps(requirements: Requirements, skills: SkillIndex) -> list[dict[str, str]]:
    """Must-have requirements no verified skill backs: ``[{skill, reason}]``."""
    return [
        {"skill": item, "reason": f"No verified fact mentions {item}."}
        for item in requirements.must_have
        if not is_held(item, skills)
    ]


def _phrase_in(phrase: str, text: str) -> bool:
    phrase = re.sub(r"\s+", " ", phrase.strip())
    if not phrase:
        return False
    body = re.escape(phrase).replace(r"\ ", r"[\s-]+")
    return re.search(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", text, re.I) is not None


def mentions_gap(text: str, gap: str, skills: SkillIndex) -> bool:
    """Whether a line names a gap requirement: one of its unbacked skills, its words, or the
    words of one of its alternatives. Errs towards True (the line is then dropped)."""
    if not text:
        return False
    missing = set(unheld_keys(gap, skills))
    if missing and any(expand({m.key}) & missing for m in find_skills(text)):
        return True
    shape = requirement_shape(gap)
    if not shape.phrase:
        return False
    if _phrase_in(gap, text):
        return True
    return any(
        _phrase_in(part, text)
        for part in shape.parts
        if normalise_name(part) not in skills.plain and requirement_key(part) not in skills.keys
    )


def keyword_coverage(
    requirements: Requirements, skills: SkillIndex, resume_texts: list[str]
) -> dict[str, Any]:
    """``{covered, missing, score}``.

    covered: held requirements that also appear on the resume (in the job's spelling; a
    verified "MySQL" on the resume covers "SQL"); missing: requirements no verified skill
    backs; score: covered / all requirements, 2 decimals.
    """
    text = "\n".join(t for t in resume_texts if t)
    found = expand({m.key for m in find_skills(text)})
    covered: list[str] = []
    missing: list[str] = []
    items = requirements.all
    for item in items:
        if not is_held(item, skills):
            missing.append(item)
            continue
        shape = requirement_shape(item)
        if not shape.phrase:
            present = [k in found for k in shape.keys]
            on_resume = any(present) if shape.any_of else all(present)
        else:
            on_resume = _phrase_in(item, text) or any(_phrase_in(p, text) for p in shape.parts)
        if on_resume:
            covered.append(item)
    score = round(len(covered) / len(items), 2) if items else 0.0
    return {"covered": covered, "missing": missing, "score": score}


def job_spelling(name: str, requirements: Requirements) -> str:
    """The job's exact spelling of a verified skill, when both are pure aliases of one skill.

    "React.js" becomes "React" for a job that says "React". A verified name with a qualifier
    ("Python (basic)") is never renamed: dropping the qualifier would inflate the claim.
    """
    key = _pure_alias_key(name)
    if key is None:
        return name
    for item in requirements.all:
        if _pure_alias_key(item) == key:
            return item.strip()
    return name
