"""The tailoring core, without a database: facts + job in, checked and rendered resume out.

Pipeline (both paths):

1. Requirements of the job (AI or code), the verified skills, the gap list.
2. A draft: ``provider.tailor`` (AI path), or code-selected verified facts with their ORIGINAL
   text as bullets (AI_PROVIDER=none). Hard-fact lines the template needs (role anchors,
   education, certifications) are always added by code, as the facts' own text.
3. ``app.honesty.check_draft`` on the whole draft (citation, code checks, inflation, judge).
4. Code filters: lines in sections code owns (AI path), any line naming a gap skill, any
   blocklisted line. Then the skills line(s), built by code from verified skill names only.
5. Render (page limit: retry once with fewer bullets), ATS round-trip.

Every line on the result cites verified, resume-visible facts; a gap skill is never on it.
"""

from __future__ import annotations

import copy
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from app.domain import AIOutputInvalid, AIUnavailable, ContactInfo
from app.honesty import check_draft, find_skills, run_code_checks, skill_keys, verified_skills_of
from app.honesty.skills import expand
from app.render import (
    PageLimitExceeded,
    ats_roundtrip,
    check_blocklist,
    choose_template,
    render_resume_pdf,
)
from app.render.plan import (
    HEADINGS,
    canonical_section,
    current_role_ids,
    experience_months_from_roles,
)
from app.render.templates import page_limit
from app.tailor.errors import GapOnResume, HonestyFailed, RenderCheckFailed
from app.tailor.requirements import (
    Requirements,
    SkillIndex,
    compute_gaps,
    job_spelling,
    keyword_coverage,
    mentions_gap,
    requirement_key,
    requirement_parts,
    resolve_requirements,
)

logger = logging.getLogger("proofcv.tailor")

EXPERIENCE = "Experience"
INTERNSHIPS = "Internships"
POSITIONS = "Positions of Responsibility"
PROJECTS = "Projects"
EDUCATION = "Education"
SKILLS = "Skills"
CERTIFICATIONS = "Certifications"
ACHIEVEMENTS = "Achievements"

# Canonical section keys (app.render.plan) whose lines code writes from the database. An AI line
# placed in one of these is dropped: degrees, grades, certification names and the skill list
# are hard facts (CLAUDE.md rule 4).
CODE_OWNED_KEYS = frozenset({"skills", "education", "certifications", "languages", "summary"})

NONE_MODE_NOTE = "none mode: no rewriting"
AI_FALLBACK_NOTE = "AI tailoring unavailable: used the original verified fact text"
SKILL_NAME_MAX = 40

_INTERN_RE = re.compile(r"\b(?:intern|internship|trainee)\b", re.I)
_POSITION_RE = re.compile(
    r"\b(?:club|society|council|committee|chapter|association|fest|nss|ncc|students?|cell|"
    r"union|volunteers?|captain|class representative)\b",
    re.I,
)
_COMPANY_RE = re.compile(
    r"\b(?:pvt|private|ltd|limited|llp|inc|corp|corporation|technologies|technology|solutions|"
    r"labs|infotech|systems|software|services|consulting|bank)\b",
    re.I,
)
_DEGREE_RE = re.compile(
    r"\b(?:b\.?\s?tech|b\.?\s?e\b|bachelor|master|m\.?\s?tech|m\.?\s?e\b|mba|mca|bca|b\.?\s?sc|"
    r"m\.?\s?sc|ph\.?\s?d|diploma|degree|b\.?\s?com|m\.?\s?com)",
    re.I,
)
_PREFIX_SEPARATORS = (":", " -", " –", " —", " |")
_MODEST_RE = re.compile(
    r"\b(?:basic|basics|beginner|familiar|learning|exposure|not expert|touched|some)\b", re.I
)


# --------------------------------------------------------------------------- small helpers


def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _text_key(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold().rstrip(" .;")


def _month(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*(\d{4})-(\d{2})(?:-\d{2})?\s*", value)
    if not match or not 1 <= int(match.group(2)) <= 12:
        return None
    return int(match.group(1)), int(match.group(2))


def _year(value: Any) -> int | None:
    if isinstance(value, str) and re.match(r"\s*\d{4}", value):
        return int(value.strip()[:4])
    return None


def _usable(fact: Any) -> bool:
    return (
        isinstance(fact, dict)
        and fact.get("status") == "verified"
        and fact.get("visibility") == "resume"
        and isinstance(fact.get("id"), str)
        and isinstance(fact.get("text"), str)
        and bool(fact["text"].strip())
    )


def role_kind(fact: dict[str, Any]) -> str:
    """``employment``, ``internship`` or ``position`` (of responsibility) for a role fact."""
    title = str(fact.get("title") or "")
    org = str(fact.get("organization") or "")
    if _POSITION_RE.search(org) and not _COMPANY_RE.search(org):
        return "position"
    if _INTERN_RE.search(title or str(fact.get("text") or "")[:60]):
        return "internship"
    return "employment"


def employment_months(roles: list[dict[str, Any]], today: date) -> int:
    """Full-time months across employment roles (internships and positions excluded)."""
    employment = [r for r in roles if r.get("type") == "role" and role_kind(r) == "employment"]
    return experience_months_from_roles(employment, today)


def _recency(fact: dict[str, Any], current: set[str]) -> str:
    if fact.get("id") in current:
        return "9999-99"
    for name in ("end_date", "start_date"):
        value = fact.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    year = re.findall(r"\b(?:19|20)\d{2}\b", str(fact.get("text") or ""))
    return max(year) if year else ""


# --------------------------------------------------------------------------- de-duplication


def dedupe_roles(roles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One role per (organisation, title); an untitled role is dropped when the same
    organisation has a titled one (it is an "overall tenure" line)."""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for role in roles:
        key = (_key(role.get("organization")), _key(role.get("title")))
        if key not in best:
            best[key] = role
            order.append(key)
            continue
        current = best[key]
        score = (
            _month(role.get("start_date")) is not None,
            _month(role.get("end_date")) is not None,
        )
        held = (
            _month(current.get("start_date")) is not None,
            _month(current.get("end_date")) is not None,
        )
        if score > held:
            best[key] = role
    titled_orgs = {org for org, title in order if title}
    return [best[k] for k in order if k[1] or k[0] not in titled_orgs]


def dedupe_by_title(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One fact per title (projects, certifications), preferring one with dates."""
    best: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for fact in facts:
        key = _key(fact.get("title")) or "text:" + _text_key(fact.get("text"))
        if key not in best:
            best[key] = fact
            order.append(key)
        elif not (best[key].get("start_date") or best[key].get("end_date")) and (
            fact.get("start_date") or fact.get("end_date")
        ):
            best[key] = fact
    return [best[k] for k in order]


def dedupe_text(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for fact in facts:
        key = _text_key(fact.get("text"))
        if key and key not in seen:
            seen.add(key)
            out.append(fact)
    return out


# --------------------------------------------------------------------------- parents


def _span(fact: dict[str, Any]) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    return _month(fact.get("start_date")), _month(fact.get("end_date"))


def parent_of(fact: dict[str, Any], reps: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one role or project entry a bullet fact belongs to, or None when not provable.

    A bullet that names a title joins the entry with that title (and organisation, if both
    name one); a bullet naming only an organisation joins that organisation's role. Dates,
    when the bullet has them, must fall inside the entry's span. Never guessed.
    """
    org, title = _key(fact.get("organization")), _key(fact.get("title"))
    if title:
        cands = [
            r
            for r in reps
            if _key(r.get("title")) == title
            and (not org or not _key(r.get("organization")) or _key(r.get("organization")) == org)
        ]
    elif org:
        cands = [r for r in reps if r.get("type") == "role" and _key(r.get("organization")) == org]
    else:
        return None
    start, end = _span(fact)
    if cands and (start or end):
        inside = []
        for cand in cands:
            c_start, c_end = _span(cand)
            if c_start is None:
                continue
            points = [p for p in (start, end) if p is not None]
            if all(c_start <= p and (c_end is None or p <= c_end) for p in points):
                inside.append(cand)
        cands = inside
    return cands[0] if len(cands) == 1 else None


# --------------------------------------------------------------------------- scoring


@dataclass(frozen=True)
class _ReqIndex:
    must: frozenset[str]
    nice: frozenset[str]
    must_phrases: tuple[str, ...]
    nice_phrases: tuple[str, ...]

    @classmethod
    def of(cls, reqs: Requirements) -> _ReqIndex:
        def split(items: list[str]) -> tuple[set[str], list[str]]:
            keys: set[str] = set()
            phrases: list[str] = []
            for item in items:
                found, _ = requirement_parts(item)
                if found:
                    keys.update(found)
                else:
                    phrases.append(item.lower())
            return keys, phrases

        must, must_p = split(reqs.must_have)
        nice, nice_p = split(reqs.nice_to_have)
        return cls(frozenset(must), frozenset(nice - must), tuple(must_p), tuple(nice_p))


def fact_skill_keys(fact: dict[str, Any]) -> set[str]:
    keys = skill_keys(s for s in fact.get("skills") or [] if isinstance(s, str))
    keys |= {m.key for m in find_skills(str(fact.get("text") or ""))}
    return expand(keys)


def score_fact(fact: dict[str, Any], req: _ReqIndex) -> float:
    keys = fact_skill_keys(fact)
    text = str(fact.get("text") or "").lower()
    score = 2.0 * len(keys & req.must) + 1.0 * len(keys & req.nice)
    score += 2.0 * sum(1 for p in req.must_phrases if p and p in text)
    score += 1.0 * sum(1 for p in req.nice_phrases if p and p in text)
    if fact.get("metrics"):
        score += 0.5
    return score


# --------------------------------------------------------------------------- lines and budgets


@dataclass
class Line:
    text: str
    fact_ids: list[str]
    section: str
    kind: str  # "content" (selected/written lines) or "anchor" (hard-fact lines code adds)
    group: str  # entry the line belongs to, for trimming
    code: bool = True  # written by code from fact text (False: written by the AI)

    def bullet(self) -> dict[str, Any]:
        return {"text": self.text, "fact_ids": list(self.fact_ids)}


@dataclass(frozen=True)
class Budget:
    role_bullets: tuple[int, ...]
    intern_bullets: tuple[int, ...]
    projects: int
    project_lines: int
    awards: int
    positions: int
    position_bullets: int
    certifications: int
    education: int
    skills: int


def budget_for(limit: int, audience: str) -> Budget:
    if limit <= 1:
        budget = Budget((4, 3, 2, 1), (3, 2, 1), 3, 1, 3, 1, 2, 3, 3, 16)
    else:
        budget = Budget((6, 5, 4, 3, 2), (3, 2), 4, 2, 4, 2, 2, 4, 3, 24)
    if audience == "startup":
        budget = Budget(**{**budget.__dict__, "projects": budget.projects + 1})
    return budget


def _nth(values: tuple[int, ...], index: int) -> int:
    return values[index] if index < len(values) else values[-1]


def section_order(template: str, audience: str) -> list[str]:
    """Section order by CLAUDE.md conventions. Startups lead with projects."""
    if template == "fresher":
        order = [EDUCATION, SKILLS, PROJECTS, INTERNSHIPS, EXPERIENCE, CERTIFICATIONS]
        order += [ACHIEVEMENTS, POSITIONS]
    elif template == "gcc":
        order = [SKILLS, EXPERIENCE, PROJECTS, CERTIFICATIONS, EDUCATION, ACHIEVEMENTS]
        order += [INTERNSHIPS, POSITIONS]
    else:
        order = [SKILLS, EXPERIENCE, PROJECTS, EDUCATION, CERTIFICATIONS, ACHIEVEMENTS]
        order += [INTERNSHIPS, POSITIONS]
    if audience == "startup":
        order.remove(PROJECTS)
        order.insert(0, PROJECTS)
    return order


# --------------------------------------------------------------------------- profile layout


@dataclass
class Profile:
    """The usable facts of a profile, de-duplicated and linked to their entries."""

    facts: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]
    employment: list[dict[str, Any]]
    internships: list[dict[str, Any]]
    positions: list[dict[str, Any]]
    projects: list[dict[str, Any]]
    education: list[list[dict[str, Any]]]  # entries, each a list of facts
    certifications: list[dict[str, Any]]
    awards: list[dict[str, Any]]
    children: dict[str, list[dict[str, Any]]]  # entry id -> bullet facts
    parent: dict[str, str]  # bullet fact id -> entry id
    current: set[str]

    @classmethod
    def of(cls, facts: list[dict[str, Any]], today: date) -> Profile:
        usable = [f for f in facts if _usable(f)]
        by_id = {f["id"]: f for f in usable}
        roles = dedupe_roles([f for f in usable if f.get("type") == "role"])
        current = current_role_ids([f for f in usable if f.get("type") == "role"])
        employment = [r for r in roles if role_kind(r) == "employment"]
        internships = [r for r in roles if role_kind(r) == "internship"]
        positions = [r for r in roles if role_kind(r) == "position"]
        projects = dedupe_text(dedupe_by_title([f for f in usable if f.get("type") == "project"]))
        certs = dedupe_by_title([f for f in usable if f.get("type") == "certification"])
        awards = dedupe_text([f for f in usable if f.get("type") == "award"])

        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for fact in (f for f in usable if f.get("type") == "education"):
            key = (_key(fact.get("organization")), _key(fact.get("title")))
            if not key[0] and not key[1]:
                key = ("text", _text_key(fact.get("text")))
            groups.setdefault(key, []).append(fact)
        education = [dedupe_text(g) for g in groups.values()]

        reps = roles + projects
        children: dict[str, list[dict[str, Any]]] = {}
        parent: dict[str, str] = {}
        for fact in dedupe_text([f for f in usable if f.get("type") == "bullet"]):
            owner = parent_of(fact, reps)
            if owner is not None:
                children.setdefault(owner["id"], []).append(fact)
                parent[fact["id"]] = owner["id"]
        # Duplicate role/project facts (same entry from several sources) map to their entry.
        rep_ids = {r["id"] for r in reps}
        for fact in usable:
            if fact.get("type") in ("role", "project") and fact["id"] not in rep_ids:
                owner = parent_of({**fact, "type": "bullet"}, reps)
                if owner is not None:
                    parent[fact["id"]] = owner["id"]
        return cls(
            facts=usable,
            by_id=by_id,
            employment=employment,
            internships=internships,
            positions=positions,
            projects=projects,
            education=education,
            certifications=certs,
            awards=awards,
            children=children,
            parent=parent,
            current=current,
        )

    def months(self, today: date) -> int:
        return employment_months(self.employment, today)


def _by_recency(facts: list[dict[str, Any]], current: set[str]) -> list[dict[str, Any]]:
    return sorted(facts, key=lambda f: _recency(f, current), reverse=True)


def _top(facts: list[dict[str, Any]], req: _ReqIndex, n: int) -> list[dict[str, Any]]:
    """The ``n`` best facts by score (stable: earlier facts win ties)."""
    if n <= 0:
        return []
    ranked = sorted(enumerate(facts), key=lambda p: (-score_fact(p[1], req), p[0]))
    return [f for _, f in ranked[:n]]


def _role_lines(
    roles: list[dict[str, Any]],
    section: str,
    per_rank: tuple[int, ...],
    profile: Profile,
    req: _ReqIndex,
    *,
    with_bullets: bool,
) -> list[Line]:
    lines: list[Line] = []
    for rank, role in enumerate(_by_recency(roles, profile.current)):
        group = f"role:{role['id']}"
        lines.append(Line(role["text"], [role["id"]], section, "anchor", group))
        if not with_bullets:
            continue
        for bullet in _top(profile.children.get(role["id"], []), req, _nth(per_rank, rank)):
            lines.append(
                Line(bullet["text"], [bullet["id"], role["id"]], section, "content", group)
            )
    return lines


def education_lines(profile: Profile, limit: int) -> list[Line]:
    entries = sorted(
        profile.education,
        key=lambda g: (
            not any(_DEGREE_RE.search(str(f.get("title") or f.get("text"))) for f in g),
            -max((_year(f.get("end_date")) or _year(f.get("start_date")) or 0) for f in g),
        ),
    )
    lines: list[Line] = []
    for entry in entries[:limit]:
        group = f"education:{entry[0]['id']}"
        for fact in entry:
            lines.append(Line(fact["text"], [fact["id"]], EDUCATION, "anchor", group))
    return lines


def certification_lines(profile: Profile, limit: int) -> list[Line]:
    certs = _by_recency(profile.certifications, set())[:limit]
    return [Line(c["text"], [c["id"]], CERTIFICATIONS, "anchor", f"cert:{c['id']}") for c in certs]


def none_draft_lines(
    profile: Profile,
    reqs: Requirements,
    *,
    template: str,
    audience: str,
    limit: int,
    source_kinds: dict[str, str] | None = None,
) -> list[Line]:
    """AI_PROVIDER=none: verified facts chosen by keyword overlap and recency, original text."""
    req = _ReqIndex.of(reqs)
    budget = budget_for(limit, audience)
    kinds = source_kinds or {}
    fresher = template == "fresher"
    lines: list[Line] = []

    lines += _role_lines(
        profile.employment, EXPERIENCE, budget.role_bullets, profile, req, with_bullets=True
    )
    if fresher:
        lines += _role_lines(
            profile.internships, INTERNSHIPS, budget.intern_bullets, profile, req, with_bullets=True
        )
        positions = _by_recency(profile.positions, profile.current)[: budget.positions]
        lines += _role_lines(
            positions, POSITIONS, (budget.position_bullets,), profile, req, with_bullets=True
        )

    def project_score(project: dict[str, Any]) -> tuple[float, str]:
        score = max(
            [score_fact(project, req)]
            + [score_fact(c, req) for c in profile.children.get(project["id"], [])]
        )
        if audience == "startup" and kinds.get(project["id"]) == "github":
            score += 1.5
        return (score, _recency(project, set()))

    ranked = sorted(enumerate(profile.projects), key=lambda p: (-project_score(p[1])[0], p[0]))
    for _, project in ranked[: budget.projects]:
        group = f"project:{project['id']}"
        lines.append(Line(project["text"], [project["id"]], PROJECTS, "content", group))
        children = profile.children.get(project["id"], [])
        for bullet in _top(children, req, budget.project_lines):
            lines.append(
                Line(bullet["text"], [bullet["id"], project["id"]], PROJECTS, "content", group)
            )

    for award in _top(profile.awards, req, budget.awards):
        lines.append(Line(award["text"], [award["id"]], ACHIEVEMENTS, "content", "awards"))

    lines += education_lines(profile, budget.education)
    lines += certification_lines(profile, budget.certifications)
    return lines


def structure_lines(
    profile: Profile,
    *,
    template: str,
    audience: str,
    limit: int,
    ai_lines: list[Line],
) -> list[Line]:
    """Hard-fact lines code adds to an AI draft: role anchors, education, certifications.

    Every employment role is anchored (a complete work history); internships and positions
    are anchored for freshers, or when an AI line cites them. A role's anchor goes in the
    section where the AI placed that role's lines.
    """
    budget = budget_for(limit, audience)
    cited: dict[str, str] = {}
    for line in ai_lines:
        for fid in line.fact_ids:
            owner = profile.parent.get(fid, fid)
            cited.setdefault(owner, line.section)
    lines: list[Line] = []
    for roles, default, always in (
        (profile.employment, EXPERIENCE, True),
        (profile.internships, INTERNSHIPS, template == "fresher"),
        (profile.positions, POSITIONS, template == "fresher"),
    ):
        for role in _by_recency(roles, profile.current):
            if not always and role["id"] not in cited:
                continue
            section = cited.get(role["id"], default)
            if canonical_section(section) not in ("experience", "internships", "positions"):
                section = default
            lines.append(Line(role["text"], [role["id"]], section, "anchor", f"role:{role['id']}"))
    lines += education_lines(profile, budget.education)
    lines += certification_lines(profile, budget.certifications)
    return lines


def attach_parents(line: dict[str, Any], profile: Profile) -> dict[str, Any]:
    """Add the role/project fact a line's bullet facts belong to, so the template can print the
    entry header from the database. Text is untouched; only provable parents are added."""
    ids = [i for i in line.get("fact_ids") or [] if isinstance(i, str)]
    if not ids or any((profile.by_id.get(i) or {}).get("type") in ("role", "project") for i in ids):
        return line
    owners = {profile.parent[i] for i in ids if i in profile.parent}
    if len(owners) != 1:
        return line
    return {**line, "fact_ids": ids + [owners.pop()]}


# --------------------------------------------------------------------------- skills line


def _names(text: str, name: str) -> bool:
    """Whole-word, case-insensitive: does ``text`` contain the skill name ``name``?"""
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return False
    pattern = r"(?<![A-Za-z0-9])" + re.escape(name).replace(r"\ ", r"\s+") + r"(?![A-Za-z0-9+#])"
    return re.search(pattern, text, re.I) is not None


def backing_facts(name: str, preferred: list[str], profile: Profile) -> list[str]:
    """Ids of facts whose own words (text, title or skills list) contain the printed skill name,
    the skill's own facts (``preferred``) first. A name no fact spells out is not backed."""
    out: list[str] = []
    candidates = [profile.by_id[i] for i in preferred if i in profile.by_id] + profile.facts
    for fact in candidates:
        if fact["id"] in out or fact.get("type") in ("language", "link"):
            continue
        words = [str(fact.get("text") or ""), str(fact.get("title") or "")]
        words += [s for s in fact.get("skills") or [] if isinstance(s, str)]
        if any(_names(w, name) for w in words):
            out.append(fact["id"])
    return out


def skills_lines(
    profile: Profile,
    reqs: Requirements,
    skills: SkillIndex,
    *,
    audience: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Skills line(s) from verified skill names only, job-relevant first.

    For GCC and MNC audiences a skill is written in the job's exact spelling when both are
    plain names of the same skill ("React.js" -> "React"). Every name is checked with the
    honesty code rules against the fact it cites; a failing name is left out.
    """
    budget = budget_for(limit, audience)
    entries: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    # Skills the candidate qualified ("Python (basic)", "Kubernetes: familiar, not expert"):
    # the qualified wording wins, and a skill whose only qualified wording is too long to
    # print is left off rather than printed bare (no claim inflation).
    hedged: set[str] = set()

    def add(name: str, fact: dict[str, Any]) -> None:
        name = re.sub(r"\s+", " ", name).strip()
        if not name:
            return
        key = requirement_key(re.sub(r"\(.*?\)", " ", name.split(":")[0]).strip() or name)
        modest = bool(_MODEST_RE.search(name))
        if modest:
            hedged.add(key)
        if len(name) > SKILL_NAME_MAX:
            return
        if key not in entries:
            entries[key] = {"name": name, "facts": [fact["id"]], "modest": modest}
            order.append(key)
            return
        entry = entries[key]
        if modest and not entry["modest"]:
            entry.update(name=name, modest=True)
            entry["facts"].insert(0, fact["id"])
        elif fact["id"] not in entry["facts"]:
            entry["facts"].append(fact["id"])

    for fact in profile.facts:
        if fact.get("type") == "skill":
            add(str(fact["text"]), fact)
    for fact in profile.facts:
        if fact.get("type") in ("language", "link"):
            continue
        for name in fact.get("skills") or []:
            if isinstance(name, str):
                add(name, fact)

    req = _ReqIndex.of(reqs)

    def rank(key: str) -> tuple[int, int, int]:
        name = entries[key]["name"]
        keys = expand(skill_keys([name]))
        tier = 0 if keys & req.must else 1 if keys & req.nice else 2
        return (tier, -len(entries[key]["facts"]), order.index(key))

    verified = verified_skills_of(profile.by_id)
    chosen: list[tuple[str, str]] = []
    for key in sorted(order, key=rank):
        if len(chosen) >= budget.skills:
            break
        entry = entries[key]
        if key in hedged and not entry["modest"]:
            continue
        name = entry["name"]
        if audience in ("gcc", "mnc"):
            name = job_spelling(name, reqs)
        backers = backing_facts(name, entry["facts"], profile)
        if not backers and name != entry["name"]:
            # The job's spelling says more than any fact ("Data Structures and Algorithms"
            # for a fact that says "Data Structures"): keep the candidate's own wording.
            name = entry["name"]
            backers = backing_facts(name, entry["facts"], profile)
        cite = backers[0] if backers else entry["facts"][0]
        if run_code_checks([{"text": name, "fact_ids": [cite]}], profile.by_id, verified, set()):
            continue
        chosen.append((name, cite))

    lines = []
    for start in range(0, len(chosen), 10):
        chunk = chosen[start : start + 10]
        ids: list[str] = []
        for _, cite in chunk:
            if cite not in ids:
                ids.append(cite)
        line = {"text": ", ".join(name for name, _ in chunk), "fact_ids": ids}
        if run_code_checks([line], profile.by_id, verified, set()):
            continue  # fail closed: never print a skills line the code rules reject
        lines.append(line)
    return lines


# --------------------------------------------------------------------------- AI lines

# Every heading a resume may carry: the fixed standard set, never an AI-chosen name.
ALLOWED_HEADINGS = frozenset(HEADINGS.values())
OTHER_HEADING = HEADINGS["other"]
SECTION_RENAMED_NOTE = "AI section headings outside the standard set were replaced by code"

# The heading code files an AI line under when the AI's heading is not a standard one, by the
# type of the entry the line's first cited fact belongs to. Code-owned types map to their
# code-owned heading, so such a line is dropped by the code-owned-section filter.
_TYPE_HEADING = {
    "project": PROJECTS,
    "award": ACHIEVEMENTS,
    "skill": SKILLS,
    "education": EDUCATION,
    "certification": CERTIFICATIONS,
    "language": HEADINGS["languages"],
}
_ROLE_HEADING = {"employment": EXPERIENCE, "internship": INTERNSHIPS, "position": POSITIONS}


def ai_heading(name: str, fact_ids: list[str], profile: Profile) -> str | None:
    """The standard heading for an AI line: the AI's heading when it is a known alias of a
    standard one, else a heading chosen by code from the cited facts. None: a forbidden or
    blocklisted heading (the line is dropped). The AI's own text is never returned."""
    canonical = canonical_section(name)
    if canonical is None:
        return None
    if canonical != "other":
        return HEADINGS[canonical]
    for fid in fact_ids:
        fact = profile.by_id.get(profile.parent.get(fid, fid))
        if fact is None:
            continue
        if fact.get("type") == "role":
            return _ROLE_HEADING[role_kind(fact)]
        if fact.get("type") in _TYPE_HEADING:
            return _TYPE_HEADING[fact["type"]]
    return OTHER_HEADING


_LIST_LABEL_RE = re.compile(r"^\s*[^:\n]{1,40}:\s*(?P<body>.+)$", re.S)
_LIST_SPLIT_RE = re.compile(r"\s*(?:[,;|/•·&+]|\band\b)\s*", re.I)
_FILLER_RE = re.compile(r"\(.*?\)|[^\w\s]", re.S)


def is_skill_list(text: str) -> bool:
    """True when a line is mostly a list of skill names ("Java, Kubernetes", "Tech stack:
    Java / Kafka / Redis"). Code owns the skills line; an AI line like this is dropped."""
    body = text
    labelled = _LIST_LABEL_RE.match(text)
    if labelled and len(_LIST_SPLIT_RE.split(labelled.group("body"))) >= 2:
        body = labelled.group("body")
    parts = [p.strip() for p in _LIST_SPLIT_RE.split(body) if p and p.strip()]
    if len(parts) < 2:
        return False
    listy = 0
    for part in parts:
        mentions = find_skills(part)
        if not mentions:
            continue
        rest = part
        for m in sorted(mentions, key=lambda m: -m.start):
            rest = rest[: m.start] + " " + rest[m.end :]
        leftover = [w for w in _FILLER_RE.sub(" ", rest).split() if not _MODEST_RE.fullmatch(w)]
        if len(leftover) <= 1:
            listy += 1
    return listy >= 2 and listy * 2 >= len(parts)


def hedged_skill_keys(profile: Profile) -> set[str]:
    """Skills the candidate verified only with a qualifier somewhere ("Kubernetes: familiar,
    not expert", "Python (basic)"): the same policy as the code-built skills line."""
    keys: set[str] = set()
    for fact in profile.facts:
        names = [s for s in fact.get("skills") or [] if isinstance(s, str)]
        if fact.get("type") == "skill":
            names.append(str(fact.get("text") or ""))
        for name in names:
            if _MODEST_RE.search(name):
                keys |= {m.key for m in find_skills(name, skill_context=True)}
    return keys


def unhedged_skill(
    text: str, fact_ids: list[str], profile: Profile, hedged: set[str]
) -> str | None:
    """A hedged skill the line names without its qualifier, unless a cited fact names the same
    skill in plain words (e.g. a bullet "Deployed the service to Kubernetes")."""
    if _MODEST_RE.search(text):
        return None
    cited = [profile.by_id[i] for i in fact_ids if i in profile.by_id]
    for mention in find_skills(text):
        if mention.key not in hedged:
            continue
        plain = any(
            fact.get("type") != "skill"
            and not _MODEST_RE.search(str(fact.get("text") or ""))
            and mention.key in {m.key for m in find_skills(str(fact.get("text") or ""))}
            for fact in cited
        )
        if not plain:
            return mention.text
    return None


# --------------------------------------------------------------------------- post-processing


def strip_project_prefix(text: str, facts: list[dict[str, Any]]) -> str:
    """Drop a leading ``"<project title>:"`` that repeats the entry heading.

    The heading is the title of the first project fact the line cites (else of its first
    cited fact). Only a strict prefix is removed, so the remaining words are still the fact's.
    """
    head = next((f for f in facts if f.get("type") == "project"), facts[0] if facts else None)
    title = re.sub(r"\s+", " ", str((head or {}).get("title") or "")).strip()
    if not title:
        return text
    stripped = text.lstrip()
    if not stripped.casefold().startswith(title.casefold()):
        return text
    rest = stripped[len(title) :]
    for sep in _PREFIX_SEPARATORS:
        if rest.startswith(sep):
            remainder = rest[len(sep) :].strip()
            if len(remainder) < 3:
                return text
            return remainder[0].upper() + remainder[1:]
    return text


def resume_texts(summary: dict[str, Any] | None, sections: list[dict[str, Any]]) -> list[str]:
    texts = [summary["text"]] if summary else []
    for section in sections:
        texts.extend(b["text"] for b in section["bullets"])
    return texts


def assert_no_gaps(
    summary: dict[str, Any] | None,
    sections: list[dict[str, Any]],
    gaps: list[dict[str, str]],
    skills: SkillIndex,
) -> None:
    """Invariant: no gap skill in any bullet, the summary, the skills line or a heading; every
    heading is a standard one (never AI text) and no heading carries a blocklisted term.
    Fails closed."""
    for section in sections:
        name = section.get("name")
        if name not in ALLOWED_HEADINGS or check_blocklist(str(name)):
            raise GapOnResume("a section heading outside the standard set reached the resume")
        for gap in gaps:
            if mentions_gap(str(name), gap["skill"], skills):
                raise GapOnResume(f"gap skill {gap['skill']!r} reached a section heading")
    for text in resume_texts(summary, sections):
        for gap in gaps:
            if mentions_gap(text, gap["skill"], skills):
                raise GapOnResume(f"gap skill {gap['skill']!r} reached a resume line")


def trim_lines(lines: list[Line]) -> tuple[list[Line], int]:
    """Fewer bullets for a page-limit retry: per entry, keep the first line and half of the
    rest; anchors (hard facts) are kept."""
    by_group: dict[str, list[int]] = {}
    for index, line in enumerate(lines):
        if line.kind == "content":
            by_group.setdefault(line.group, []).append(index)
    drop: set[int] = set()
    for group, indexes in by_group.items():
        keep = 1 if group.startswith("project:") else max(1, math.ceil(len(indexes) / 2))
        drop.update(indexes[keep:])
    kept = [line for i, line in enumerate(lines) if i not in drop]
    return kept, len(drop)


def assemble(lines: list[Line], order: list[str]) -> list[dict[str, Any]]:
    """Sections in convention order (unknown names after, in first-seen order)."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    seen: list[str] = []
    for line in lines:
        if line.section not in buckets:
            buckets[line.section] = []
            seen.append(line.section)
        buckets[line.section].append(line.bullet())
    names = [n for n in order if n in buckets] + [n for n in seen if n not in order]
    return [{"name": name, "bullets": buckets[name]} for name in names if buckets[name]]


# --------------------------------------------------------------------------- the core


@dataclass
class TailorResult:
    summary: dict[str, Any] | None
    sections: list[dict[str, Any]]
    honesty_report: dict[str, Any]
    keyword_coverage: dict[str, Any]
    gaps: list[dict[str, str]]
    template: str
    page_count: int
    experience_months: int
    requirements: Requirements
    mode: str  # "ai" or "none"
    notes: list[str] = field(default_factory=list)
    pdf: bytes = field(default=b"", repr=False)

    @property
    def cited_fact_ids(self) -> list[str]:
        seen: list[str] = []
        lines = ([self.summary] if self.summary else []) + [
            b for s in self.sections for b in s["bullets"]
        ]
        for line in lines:
            for fid in line["fact_ids"]:
                if fid not in seen:
                    seen.append(fid)
        return seen


def _drop(report: dict[str, Any], index: int, line: dict[str, Any], reason: str) -> None:
    report["dropped_bullets"].append(
        {
            "bullet_index": index,
            "text": str(line.get("text") or ""),
            "fact_ids": [i for i in line.get("fact_ids") or [] if isinstance(i, str)],
            "reason": reason,
        }
    )


def _ai_line_problem(
    text: str, fact_ids: list[str], profile: Profile, hedged: set[str]
) -> str | None:
    """Why code drops an AI line the honesty layers kept, or None."""
    if is_skill_list(text):
        return (
            "skill_list: a list of skill names; the skills line is written by code from "
            "verified skill names only"
        )
    bare = unhedged_skill(text, fact_ids, profile, hedged)
    if bare is not None:
        return (
            f"hedged_skill: {bare} is verified only with a qualifier (e.g. familiar, basic); "
            "the line drops it"
        )
    return None


def _ai_draft(
    provider: Any,
    profile: Profile,
    job: dict[str, Any],
    reqs: Requirements,
    audience: str,
    limit: int,
) -> dict[str, Any] | None:
    if provider is None or getattr(provider, "name", None) == "none":
        return None
    job_for_ai = {
        "title": job.get("title"),
        "company": job.get("company_name"),
        "company_type": job.get("company_type"),
        "description": job.get("text") or "",
        "requirements": reqs.as_dict(),
    }
    facts = [copy.deepcopy(f) for f in profile.facts]
    try:
        draft = provider.tailor(facts, job_for_ai, audience, limit)
    except (AIUnavailable, AIOutputInvalid) as exc:
        logger.info("AI tailoring unavailable (%s): none-mode fallback", type(exc).__name__)
        return None
    return draft if isinstance(draft, dict) else None


def tailor_core(
    facts: list[dict[str, Any]],
    job: dict[str, Any],
    *,
    audience: str,
    max_pages: int | None,
    provider: Any,
    contact: ContactInfo | None = None,
    source_kinds: dict[str, str] | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> TailorResult:
    """Tailor, check and render one resume. Nothing is stored here.

    ``facts`` are fact dicts (id, type, text, organization, title, start_date, end_date,
    metrics, skills, status, visibility); only verified, resume-visible ones are used.
    ``job`` is ``{source, job_id, title, company_name, company_type, text,
    must_have_skills, nice_to_have_skills}``. ``provider`` should already be bound to the
    candidate's contact (so the AI layer redacts it). Raises :class:`HonestyFailed`,
    :class:`PageLimitExceeded`, :class:`RenderCheckFailed`; AIOutputInvalid from the judge
    propagates (fail the request).
    """
    today = today or datetime.now(UTC).date()
    profile = Profile.of(facts, today)
    reqs = resolve_requirements(job, provider)
    skills = SkillIndex.of(verified_skills_of(profile.by_id))
    gaps = compute_gaps(reqs, skills)

    months = profile.months(today)
    template = choose_template(months, audience)
    limit = page_limit(template, months, max_pages)
    order = section_order(template, audience)
    notes: list[str] = []

    # ---- draft
    raw = _ai_draft(provider, profile, job, reqs, audience, limit)
    mode = "ai" if raw is not None else "none"
    if mode == "ai":
        summary = raw.get("summary") if isinstance(raw.get("summary"), dict) else None
        ai_lines: list[Line] = []
        renamed = False
        for section in raw.get("sections") or []:
            if not isinstance(section, dict):
                continue
            ai_name = str(section.get("name") or "")
            for bullet in section.get("bullets") or []:
                bullet = bullet if isinstance(bullet, dict) else {}
                bullet = attach_parents(bullet, profile)
                ids = [i for i in bullet.get("fact_ids") or [] if isinstance(i, str)]
                owner = next((profile.parent.get(i, i) for i in ids), "")
                # Never the AI's heading text: a standard heading, or "" (forbidden: dropped).
                name = ai_heading(ai_name, ids, profile) or ""
                renamed = renamed or (bool(name) and canonical_section(ai_name) == "other")
                ai_lines.append(
                    Line(
                        str(bullet.get("text") or ""),
                        list(bullet.get("fact_ids") or []),
                        name,
                        "content",
                        f"ai:{name}:{owner}",
                        code=False,
                    )
                )
        if renamed:
            notes.append(SECTION_RENAMED_NOTE)
        lines = ai_lines + structure_lines(
            profile, template=template, audience=audience, limit=limit, ai_lines=ai_lines
        )
    else:
        summary = None
        if provider is not None and getattr(provider, "name", None) != "none":
            notes.append(AI_FALLBACK_NOTE)
        notes.append(NONE_MODE_NOTE)
        lines = none_draft_lines(
            profile,
            reqs,
            template=template,
            audience=audience,
            limit=limit,
            source_kinds=source_kinds,
        )

    draft = {
        "summary": summary,
        "sections": [{"name": line.section, "bullets": [line.bullet()]} for line in lines],
        "selected_fact_ids": [],
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
    }

    # ---- honesty layers 2 to 4 (the judge only in AI mode; none mode is verbatim)
    judge = provider if mode == "ai" else None
    cleaned, report = check_draft(draft, profile.by_id, judge, contact=contact)
    report = copy.deepcopy(report)
    dropped = {d["bullet_index"] for d in report["dropped_bullets"]}
    kept = [(i, line) for i, line in enumerate(lines) if i not in dropped]
    if len(kept) != sum(len(s["bullets"]) for s in cleaned["sections"]):
        raise RuntimeError("honesty output does not match the draft")  # fail closed

    # ---- code filters on what the honesty layers kept
    hedged = hedged_skill_keys(profile)
    code_keys = {_text_key(line.text) for _, line in kept if line.code}
    seen_ai: set[str] = set()
    final: list[Line] = []
    for index, line in kept:
        key = canonical_section(line.section) if line.section else None
        if not line.code and not line.section:
            _drop(
                report,
                index,
                line.bullet(),
                "forbidden_section: the AI placed this line under a heading that is never printed",
            )
            continue
        if not line.code and (key is None or key in CODE_OWNED_KEYS):
            _drop(
                report,
                index,
                line.bullet(),
                f"code_owned_section: '{line.section}' lines are written by code from the "
                "database, not by the AI",
            )
            continue
        gap = next((g["skill"] for g in gaps if mentions_gap(line.text, g["skill"], skills)), None)
        if gap is not None:
            _drop(
                report,
                index,
                line.bullet(),
                f"gap_on_resume: {gap} is on the gap list (no verified fact backs it)",
            )
            continue
        blocked = check_blocklist(line.text)
        if blocked:
            _drop(report, index, line.bullet(), "blocklist: " + ", ".join(blocked))
            continue
        if not line.code:
            reason = _ai_line_problem(line.text, line.fact_ids, profile, hedged)
            if reason is None:
                text_key = _text_key(line.text)
                if text_key in code_keys or text_key in seen_ai:
                    reason = "duplicate: the same line is already on the resume"
                seen_ai.add(text_key)
            if reason is not None:
                _drop(report, index, line.bullet(), reason)
                continue
        if key == "projects":
            cited = [profile.by_id[i] for i in line.fact_ids if i in profile.by_id]
            line = Line(
                strip_project_prefix(line.text, cited),
                line.fact_ids,
                line.section,
                line.kind,
                line.group,
                line.code,
            )
        final.append(line)

    summary = cleaned.get("summary")
    if summary is not None:
        text = str(summary.get("text") or "")
        gap = next((g["skill"] for g in gaps if mentions_gap(text, g["skill"], skills)), None)
        blocked = check_blocklist(text)
        ids = [i for i in summary.get("fact_ids") or [] if isinstance(i, str)]
        problem = _ai_line_problem(text, ids, profile, hedged)
        if gap is not None or blocked or problem is not None:
            reason = (
                f"gap_on_resume: {gap} is on the gap list (no verified fact backs it)"
                if gap is not None
                else "blocklist: " + ", ".join(blocked)
                if blocked
                else str(problem)
            )
            _drop(report, -1, summary, reason)
            summary = None
        else:
            summary = {"text": text, "fact_ids": list(summary.get("fact_ids") or [])}
    report["dropped_bullets"].sort(key=lambda d: d["bullet_index"])

    # AI path: at least one AI-written line must survive; none path: any verified line.
    passed = any(not line.code for line in final) if mode == "ai" else bool(final)
    report["passed"] = passed
    if not passed:
        raise HonestyFailed(report)

    # ---- skills line(s), written by code from verified skill names
    skill_lines = [
        Line(s["text"], s["fact_ids"], SKILLS, "anchor", "skills")
        for s in skills_lines(profile, reqs, skills, audience=audience, limit=limit)
    ]
    final = final + skill_lines

    # ---- render, retrying once with fewer bullets
    page_count = 0
    pdf = b""
    trimmed_total = 0
    for attempt in (0, 1):
        sections = assemble(final, order)
        assert_no_gaps(summary, sections, gaps, skills)
        resume = {"summary": summary, "sections": sections, "template": template}
        try:
            result = render_resume_pdf(
                resume,
                profile.by_id,
                contact,
                template,
                max_pages=max_pages,
                experience_months=months,
                today=today,
            )
        except PageLimitExceeded:
            if attempt == 1:
                raise
            final, trimmed = trim_lines(final)
            trimmed_total += trimmed
            if trimmed == 0:
                raise
            continue
        problems = ats_roundtrip(
            resume,
            profile.by_id,
            result.pdf,
            template=template,
            experience_months=months,
            today=today,
        )
        if problems:
            raise RenderCheckFailed(problems)
        page_count, pdf = result.page_count, result.pdf
        break
    if trimmed_total:
        notes.append(f"trimmed {trimmed_total} lines to fit {limit} page(s)")

    coverage = keyword_coverage(reqs, skills, resume_texts(summary, sections))
    logger.info(
        "tailored: mode=%s template=%s pages=%d lines=%d dropped=%d gaps=%d",
        mode,
        template,
        page_count,
        sum(len(s["bullets"]) for s in sections),
        len(report["dropped_bullets"]),
        len(gaps),
    )
    return TailorResult(
        summary=summary,
        sections=sections,
        honesty_report=report,
        keyword_coverage=coverage,
        gaps=gaps,
        template=template,
        page_count=page_count,
        experience_months=months,
        requirements=reqs,
        mode=mode,
        notes=notes,
        pdf=pdf,
    )
