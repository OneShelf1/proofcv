"""Turn a stored resume (contract ``Resume`` shape) into a layout plan, without any PDF work.

The plan is the single source for both the renderer and the ATS round-trip, so the check looks
for exactly what was printed.

Rule 4 of CLAUDE.md is enforced here: hard facts (job titles, employers, dates, degrees, colleges,
grades, certification names) are read from the verified facts that the lines cite, never parsed
out of the AI-written bullet text. Bullet text is printed as written (it was already checked by
the honesty layer). The header comes from ``ContactInfo`` only.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from app.domain import ContactInfo

from .blocklist import check_blocklist
from .errors import UnverifiedFactError
from .templates import TEMPLATES, show_grades

Style = Literal["text", "bullets", "entries"]

# --------------------------------------------------------------------------- sections

_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "summary": (
        "summary",
        "profile",
        "professional summary",
        "profile summary",
        "career objective",
        "objective",
        "about",
    ),
    "experience": (
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
        "work history",
    ),
    "internships": ("internship", "internships", "internship experience"),
    "projects": ("project", "projects", "academic projects", "personal projects", "key projects"),
    "education": (
        "education",
        "academics",
        "academic background",
        "educational qualifications",
        "academic qualifications",
    ),
    "skills": ("skills", "technical skills", "key skills", "core skills", "skills summary"),
    "certifications": (
        "certification",
        "certifications",
        "certificates",
        "courses",
        "courses and certifications",
        "licenses and certifications",
        "licences and certifications",
    ),
    "achievements": (
        "achievements",
        "awards",
        "honours",
        "honors",
        "awards and achievements",
        "accomplishments",
        "competitive programming",
        "hackathons",
    ),
    "positions": (
        "positions of responsibility",
        "position of responsibility",
        "leadership",
        "extracurricular",
        "extra-curricular activities",
        "extracurricular activities",
    ),
    "languages": ("languages", "languages known"),
    # A short fixed list of other standard headings. Any other name gets "Additional
    # Information": section names come from tailoring output and cite no fact, so free text is
    # never printed as a heading.
    "publications": ("publications", "papers", "research papers", "research publications"),
    "open_source": (
        "open source",
        "open-source",
        "open source contributions",
        "open-source contributions",
    ),
    "volunteering": ("volunteering", "volunteer experience", "volunteer work", "social work"),
    "interests": ("interests", "hobbies", "hobbies and interests", "areas of interest"),
}
_ALIAS_TO_KEY = {alias: key for key, aliases in _SECTION_ALIASES.items() for alias in aliases}

HEADINGS: dict[str, str] = {
    "summary": "Summary",
    "experience": "Experience",
    "internships": "Internships",
    "projects": "Projects",
    "education": "Education",
    "skills": "Skills",
    "certifications": "Certifications",
    "achievements": "Achievements",
    "positions": "Positions of Responsibility",
    "languages": "Languages",
    "publications": "Publications",
    "open_source": "Open Source",
    "volunteering": "Volunteering",
    "interests": "Interests",
    "other": "Additional Information",
}

# Never printed (CLAUDE.md "Leave off"): such a section is dropped whatever it holds.
FORBIDDEN_SECTIONS = frozenset(
    {
        "declaration",
        "references",
        "reference",
        "referees",
        "personal details",
        "personal information",
        "personal profile",
        "personal data",
        "biodata",
        "bio data",
    }
)
# Words that mark a section as one of the above whatever else its name says ("Self Declaration",
# "Personal Info", "Hobbies & Personal Details", "Family Background").
_FORBIDDEN_WORDS_RE = re.compile(
    r"\b(?:declarations?|references?|referees?|personal|bio[\s-]?data|family|passport|photo"
    r"|photograph|dob)\b"
)

# Sections whose lines hang under an entry header built from a cited fact of these types.
_ANCHOR_TYPES: dict[str, tuple[str, ...]] = {
    "experience": ("role",),
    "internships": ("role",),
    "positions": ("role",),
    "projects": ("project",),
    "education": ("education",),
    "certifications": ("certification",),
}
_TEXT_SECTIONS = frozenset({"summary", "skills", "languages"})
_ROLE_SECTIONS = frozenset({"experience", "internships", "positions"})
_NEWEST_FIRST = _ROLE_SECTIONS
# In these sections a line that only restates its entry's own fact (e.g. the role fact's text
# "Software Engineer at X, Jul 2021 - Jun 2022") is not printed again under the header that
# already shows those hard facts from the database.
_RESTATEMENT_SECTIONS = frozenset(
    {"experience", "internships", "positions", "education", "certifications"}
)

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
DATE_RANGE_SEPARATOR = " – "  # en dash
PRESENT = "Present"


# --------------------------------------------------------------------------- plan types


@dataclass(frozen=True)
class Connection:
    text: str
    url: str | None = None


@dataclass
class PlanEntry:
    title: str | None = None  # bold: job title, degree, project or certification name
    subtitle: str | None = None  # employer, college, issuer
    date: str | None = None
    detail: str | None = None  # grades line (education only)
    lines: list[str] = field(default_factory=list)  # bullet texts, printed as written
    _sort: tuple[str, str] = ("", "")  # (end or "9999-99" when ongoing, start)


@dataclass
class PlanSection:
    key: str
    heading: str
    style: Style
    entries: list[PlanEntry]

    @property
    def lines(self) -> list[str]:
        return [line for entry in self.entries for line in entry.lines]


@dataclass
class Plan:
    template: str
    name: str | None
    connections: list[Connection]
    sections: list[PlanSection]
    # Line texts not printed because they only restate their entry header (see above).
    suppressed: list[str] = field(default_factory=list)
    experience_months: int = 0


# --------------------------------------------------------------------------- helpers


def normalise(text: str) -> str:
    """Fold text for comparison: NFKC, plain dashes and quotes, no whitespace, lower case."""
    text = unicodedata.normalize("NFKC", text).replace("­", "")
    text = re.sub(r"[‐-―−]", "-", text)
    text = re.sub(r"[‘’‚‛′]", "'", text)
    text = re.sub(r"[“”„‟″]", '"', text)
    return re.sub(r"\s+", "", text).lower()


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def _key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _parse_month(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*(\d{4})-(\d{2})(?:-\d{2})?\s*", value)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    return year, month


def _month_key(parsed: tuple[int, int] | None) -> str:
    return f"{parsed[0]:04d}-{parsed[1]:02d}" if parsed else ""


def format_month(value: Any) -> str | None:
    """``"2021-07"`` -> ``"Jul 2021"``; anything unparseable -> ``None``."""
    parsed = _parse_month(value)
    if parsed is None:
        return None
    return f"{MONTHS[parsed[1] - 1]} {parsed[0]}"


def _format_number(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


def _status_ok(fact: dict[str, Any]) -> bool:
    # Fail closed: a fact with no visibility key is not resume-visible.
    return fact.get("status") == "verified" and fact.get("visibility") == "resume"


def cited_facts(line: dict[str, Any], facts_by_id: dict[str, dict[str, Any]]) -> list[dict]:
    """The verified facts a line cites. Raises if any id is missing, unknown or not usable."""
    ids = line.get("fact_ids") or []
    if not ids:
        raise UnverifiedFactError("a resume line cites no fact")
    facts = []
    for fact_id in ids:
        fact = facts_by_id.get(fact_id)
        if fact is None or not _status_ok(fact):
            raise UnverifiedFactError(
                f"a resume line cites fact {fact_id!r}, which is unknown, unverified or private"
            )
        facts.append(fact)
    return facts


def canonical_section(name: str) -> str | None:
    """Canonical key for a section name: a known key, ``"other"`` if unknown, None if forbidden.

    Only standard headings are ever printed (``HEADINGS``); an unknown name is never echoed.
    A name that is or contains a forbidden section, or any blocklisted term, is refused.
    """
    folded = re.sub(r"\s+", " ", name.replace("&", "and")).strip().lower().rstrip(":").strip()
    if folded in FORBIDDEN_SECTIONS:
        return None
    if folded in _ALIAS_TO_KEY:
        return _ALIAS_TO_KEY[folded]
    if _FORBIDDEN_WORDS_RE.search(folded) or check_blocklist(name):
        return None
    return "other"


# --------------------------------------------------------------------------- dates


def role_date(fact: dict[str, Any], *, current: bool = False) -> str | None:
    """Date range for a role: ``Jul 2021 – Jun 2022``, ``Oct 2023 – Present``.

    A null end date means "ongoing or not stated", so "Present" is printed only for a role the
    caller has established is current (see :func:`current_role_ids`); otherwise a role with no
    end prints its start month alone.
    """
    start, end = format_month(fact.get("start_date")), format_month(fact.get("end_date"))
    if start and end:
        return start if start == end else f"{start}{DATE_RANGE_SEPARATOR}{end}"
    if start and current:
        return f"{start}{DATE_RANGE_SEPARATOR}{PRESENT}"
    return start or end


def span_date(fact: dict[str, Any]) -> str | None:
    """Projects and certifications: a range when both ends are known, else the one known month.

    A missing end is not printed as "Present": for these types it may only mean "not stated".
    """
    start, end = format_month(fact.get("start_date")), format_month(fact.get("end_date"))
    if start and end:
        return start if start == end else f"{start}{DATE_RANGE_SEPARATOR}{end}"
    return start or end


_YEAR_RANGE_RE = re.compile(r"\b((?:19|20)\d{2})\s*(?:-|–|—|to)\s*((?:19|20)?\d{2})\b")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def education_date(fact: dict[str, Any]) -> str | None:
    """Years for an education entry, from the fact's dates or, failing that, its verified text."""
    start, end = _parse_month(fact.get("start_date")), _parse_month(fact.get("end_date"))
    if start and end:
        return str(start[0]) if start[0] == end[0] else f"{start[0]}{DATE_RANGE_SEPARATOR}{end[0]}"
    if start or end:
        return str((start or end)[0])  # type: ignore[index]
    text = str(fact.get("text") or "")
    match = _YEAR_RANGE_RE.search(text)
    if match:
        first, second = match.group(1), match.group(2)
        if len(second) == 2:
            second = first[:2] + second
        if int(second) >= int(first):
            return f"{first}{DATE_RANGE_SEPARATOR}{second}"
    years = _YEAR_RE.findall(text)
    return years[-1] if years else None


def grade(metric: dict[str, Any]) -> str | None:
    """A grade metric as printed: ``CGPA 8.4/10``, ``CGPA 7.6``, ``84%``; None if not a grade."""
    unit = _clean(metric.get("unit")) or ""
    folded = unit.lower()
    value = _format_number(metric.get("value"))
    if folded in {"%", "percent", "percentage", "per cent", "marks %", "% marks"}:
        return f"{value}%"
    if re.search(r"\b(?:c|s)?gpa\b|\bcpi\b", folded):
        label, _, scale = unit.partition("/")
        scale = scale.strip()
        return f"{label.strip()} {value}/{scale}" if scale else f"{label.strip()} {value}"
    return None


def _fact_ref(fact: dict[str, Any]) -> str:
    return str(fact.get("id") or f"obj:{id(fact)}")


def current_role_ids(roles: list[dict[str, Any]]) -> set[str]:
    """Ids of the roles that are unambiguously current.

    A role is current when it has a start date, no end date, and the newest start date of all
    the given roles (ties, e.g. the same role imported from two sources, all count). An older
    role with no end date is "not stated", not "Present", even if its text says "Till Date":
    that text may come from an old resume.
    """
    starts = [p for p in (_parse_month(f.get("start_date")) for f in roles) if p]
    if not starts:
        return set()
    newest = max(starts)
    return {
        _fact_ref(f)
        for f in roles
        if _parse_month(f.get("start_date")) == newest and _parse_month(f.get("end_date")) is None
    }


def _months_between(start: tuple[int, int], end: tuple[int, int]) -> int:
    return (end[0] - start[0]) * 12 + (end[1] - start[1]) + 1


def experience_months_from_roles(
    roles: list[dict[str, Any]], today: date, *, current: set[str] | None = None
) -> int:
    """Full-time months across role facts (internships excluded), overlaps counted once.

    A role with no end date counts up to today only if it is current (``current`` ids, by
    default :func:`current_role_ids` of ``roles``); otherwise only its start month counts.
    """
    if current is None:
        current = current_role_ids(roles)
    intervals = []
    for fact in roles:
        if re.search(r"\b(intern|internship|trainee)\b", str(fact.get("title") or ""), re.I):
            continue
        start = _parse_month(fact.get("start_date"))
        if start is None:
            continue
        end = _parse_month(fact.get("end_date"))
        if end is None:
            end = (today.year, today.month) if _fact_ref(fact) in current else start
        if end < start:
            continue
        intervals.append((start, end))
    total, current = 0, None
    for start, end in sorted(intervals):
        if current is None or start > current[1]:
            if current is not None:
                total += _months_between(*current)
            current = (start, end)
        elif end > current[1]:
            current = (current[0], end)
    if current is not None:
        total += _months_between(*current)
    return total


# --------------------------------------------------------------------------- header


def format_phone(phone: str) -> str:
    """Indian numbers as ``+91 XXXXX XXXXX``; numbers already in +CC form are kept."""
    raw = re.sub(r"\s+", " ", phone).strip()
    if raw.startswith("+"):
        return raw
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    elif len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 10:
        return f"+91 {digits[:5]} {digits[5:]}"
    return raw


_URL_RE = re.compile(r"^https?://[^\s\"<>\\]+$", re.I)


def display_url(url: str) -> str:
    text = re.sub(r"^https?://", "", url.strip(), flags=re.I)
    text = re.sub(r"^www\.", "", text, flags=re.I)
    return text.rstrip("/")


def _link_rank(url: str) -> int:
    folded = url.lower()
    if "linkedin." in folded:
        return 0
    if "github." in folded or "gitlab." in folded:
        return 1
    return 2


def header_connections(contact: ContactInfo | None) -> list[Connection]:
    """City, +91 phone, email, then LinkedIn, GitHub and other links. Nothing else."""
    if contact is None:
        return []
    connections: list[Connection] = []
    city = _clean(contact.city)
    if city:
        connections.append(Connection(city))
    phone = _clean(contact.phone)
    if phone:
        connections.append(Connection(format_phone(phone)))
    email = _clean(contact.email)
    if email:
        connections.append(Connection(email, f"mailto:{email}" if _linkable_email(email) else None))
    links = [link.strip() for link in (contact.links or ()) if link and link.strip()]
    for link in sorted(links, key=_link_rank):
        if not re.match(r"^https?://", link, re.I):
            link = "https://" + link
        if _URL_RE.match(link):
            connections.append(Connection(display_url(link), link))
    return connections


def _linkable_email(value: str) -> bool:
    return re.fullmatch(r"[^\s\"<>\\]+@[^\s\"<>\\]+", value) is not None


# --------------------------------------------------------------------------- plan building


def _is_restatement(text: str, facts: list[dict[str, Any]], anchor_types: tuple[str, ...]) -> bool:
    if not all(fact.get("type") in anchor_types for fact in facts):
        return False
    folded = normalise(text).rstrip(".")
    return any(
        folded == normalise(str(fact.get(name) or "")).rstrip(".")
        for fact in facts
        for name in ("text", "title")
    )


@dataclass
class _EntryBuilder:
    anchors: list[dict[str, Any]] = field(default_factory=list)  # facts of the anchor type
    fallbacks: list[dict[str, Any]] = field(default_factory=list)  # other cited facts
    lines: list[str] = field(default_factory=list)

    def source(self) -> list[dict[str, Any]]:
        return self.anchors or self.fallbacks


def _entry_key(fact: dict[str, Any]) -> tuple[str, str]:
    return (_key(_clean(fact.get("title"))), _key(_clean(fact.get("organization"))))


@dataclass(frozen=True)
class _Context:
    """What entry building needs to know beyond the lines of one section."""

    # Every verified, resume-visible fact of each anchor type ("role", "education", ...).
    known: dict[str, list[dict[str, Any]]]
    current_roles: set[str]
    today: date


def _fact_span(fact: dict[str, Any]) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    return _parse_month(fact.get("start_date")), _parse_month(fact.get("end_date"))


def _unique_parent(
    fact: dict[str, Any], anchor_types: tuple[str, ...], ctx: _Context
) -> tuple[str, str] | None:
    """The entry key of the one anchor fact that provably contains ``fact``, else None.

    A line that cites no anchor fact (e.g. a bullet fact naming only its employer) is attached
    to an entry only when exactly one known anchor (same organisation, same title if the fact
    names one) has a known date range that contains the fact's own dates. Nothing is guessed
    from the organisation alone: two roles at one employer must not swap their work.
    """
    org = _key(_clean(fact.get("organization")))
    title = _key(_clean(fact.get("title")))
    f_start, f_end = _fact_span(fact)
    if not org or (f_start is None and f_end is None):
        return None
    matches: set[tuple[str, str]] = set()
    for anchor in (a for t in anchor_types for a in ctx.known.get(t, [])):
        key = _entry_key(anchor)
        if key[1] != org or not key[0] or (title and key[0] != title):
            continue
        a_start, a_end = _fact_span(anchor)
        if a_start is None:
            continue
        if a_end is None:
            if _fact_ref(anchor) not in ctx.current_roles:
                continue  # end not stated: the range is unknown
            a_end = (ctx.today.year, ctx.today.month)
        if all(a_start <= point <= a_end for point in (f_start, f_end) if point is not None):
            matches.add(key)
    return matches.pop() if len(matches) == 1 else None


def _entry_date(section_key: str, source: list[dict[str, Any]], ctx: _Context) -> str | None:
    """The printed date of an entry, by the type of fact that heads it."""
    if section_key == "education":
        education = [f for f in source if f.get("type") == "education"]
        if education:
            return next((d for d in (education_date(f) for f in education) if d), None)
    dated = next((f for f in source if f.get("start_date") or f.get("end_date")), source[0])
    if dated.get("type") == "role" and section_key in _ROLE_SECTIONS:
        return role_date(dated, current=_fact_ref(dated) in ctx.current_roles)
    return span_date(dated)


def _entry_sort(source: list[dict[str, Any]], ctx: _Context) -> tuple[str, str]:
    dated = next((f for f in source if f.get("start_date") or f.get("end_date")), source[0])
    start, end = _fact_span(dated)
    if end is None and start is not None:
        # A current role sorts first; any other open-ended fact sorts by its start month.
        current = dated.get("type") == "role" and _fact_ref(dated) in ctx.current_roles
        return ("9999-99" if current else _month_key(start), _month_key(start))
    return (_month_key(end), _month_key(start))


def _build_entries(
    section_key: str,
    lines: list[tuple[str, list[dict[str, Any]]]],
    *,
    grades: bool,
    suppressed: list[str],
    ctx: _Context,
) -> list[PlanEntry]:
    anchor_types = _ANCHOR_TYPES[section_key]
    # Entries headed by an anchor fact, and entries headed by some other cited fact (kept apart
    # so a bullet fact is never merged into a role entry because their names look alike).
    builders: dict[tuple[str, str, str], _EntryBuilder] = {}
    loose = _EntryBuilder()  # lines with no fact that can head an entry

    # First pass: the anchor entries, so later lines can join an entry built further down.
    for _, facts in lines:
        anchors = [f for f in facts if f.get("type") in anchor_types]
        if anchors:
            builders.setdefault(("anchor", *_entry_key(anchors[0])), _EntryBuilder())

    for text, facts in lines:
        anchors = [f for f in facts if f.get("type") in anchor_types]
        fallbacks = [
            f
            for f in facts
            if f.get("type") not in ("skill", "language", "link")
            and f not in anchors
            and (_clean(f.get("organization")) or _clean(f.get("title")))
        ]
        if anchors:
            key: tuple[str, str, str] = ("anchor", *_entry_key(anchors[0]))
        elif fallbacks:
            parent = next(
                (p for p in (_unique_parent(f, anchor_types, ctx) for f in fallbacks) if p),
                None,
            )
            if parent is not None and ("anchor", *parent) in builders:
                key = ("anchor", *parent)
            else:
                key = ("fallback", *_entry_key(fallbacks[0]))
        else:
            loose.lines.append(text)
            continue
        builder = builders.setdefault(key, _EntryBuilder())
        for fact in anchors:
            if fact not in builder.anchors:
                builder.anchors.append(fact)
        if key[0] == "fallback":
            for fact in fallbacks:
                if fact not in builder.fallbacks:
                    builder.fallbacks.append(fact)
        if section_key in _RESTATEMENT_SECTIONS and _is_restatement(text, facts, anchor_types):
            suppressed.append(text)
        else:
            builder.lines.append(text)

    entries: list[PlanEntry] = []
    for builder in builders.values():
        source = builder.source()
        if not source:  # pragma: no cover - every builder gets a fact
            continue
        head = source[0]
        title = _clean(head.get("title"))
        subtitle = _clean(head.get("organization"))
        if title and subtitle and _key(title) == _key(subtitle):
            subtitle = None
        detail = None
        if section_key == "education" and grades:
            # Grades only from education facts: a "40%" on a bullet fact is not a grade.
            found: list[str] = []
            for fact in (f for f in source if f.get("type") == "education"):
                for metric in fact.get("metrics") or []:
                    printed = grade(metric) if isinstance(metric, dict) else None
                    if printed and printed not in found:
                        found.append(printed)
            detail = ", ".join(found) or None
        entries.append(
            PlanEntry(
                title=title,
                subtitle=subtitle,
                date=_entry_date(section_key, source, ctx),
                detail=detail,
                lines=builder.lines,
                _sort=_entry_sort(source, ctx),
            )
        )

    if section_key in _NEWEST_FIRST:
        dated_entries = [e for e in entries if e._sort != ("", "")]
        undated = [e for e in entries if e._sort == ("", "")]
        entries = sorted(dated_entries, key=lambda e: e._sort, reverse=True) + undated
    if loose.lines:
        entries.append(PlanEntry(lines=loose.lines))
    return entries


def build_plan(
    resume: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    contact: ContactInfo | None,
    template: str,
    *,
    experience_months: int | None = None,
    today: date | None = None,
) -> Plan:
    """Lay out a resume for ``template``. Raises UnverifiedFactError on an unproven line."""
    if template not in TEMPLATES:
        raise ValueError(f"unknown template {template!r}; expected one of {sorted(TEMPLATES)}")
    spec = TEMPLATES[template]
    today = today or date.today()

    # Collect lines per canonical section, merging sections that map to the same key.
    collected: dict[str, tuple[str, list[tuple[str, list[dict[str, Any]]]]]] = {}
    summary = resume.get("summary")
    if summary:
        text = _clean(summary.get("text"))
        facts = cited_facts(summary, facts_by_id)
        if text:
            collected["summary"] = (HEADINGS["summary"], [(text, facts)])
    for section in resume.get("sections") or []:
        name = str(section.get("name") or "")
        key = canonical_section(name)
        if key is None:
            continue
        heading = HEADINGS[key]
        bucket = collected.setdefault(key, (heading, []))[1]
        for bullet in section.get("bullets") or []:
            facts = cited_facts(bullet, facts_by_id)
            text = _clean(bullet.get("text"))
            if text:
                bucket.append((text, facts))

    # Every usable fact of the anchor types: decides which role is current and which entry a
    # line without its own role/education fact may provably belong to.
    known: dict[str, list[dict[str, Any]]] = {}
    for candidate in facts_by_id.values():
        if isinstance(candidate, dict) and _status_ok(candidate):
            known.setdefault(str(candidate.get("type")), []).append(candidate)
    ctx = _Context(known=known, current_roles=current_role_ids(known.get("role", [])), today=today)

    if experience_months is None:
        roles = [
            f
            for _, facts in collected.get("experience", ("", []))[1]
            for f in facts
            if f.get("type") == "role"
        ]
        experience_months = experience_months_from_roles(roles, today, current=ctx.current_roles)
    grades = show_grades(template, experience_months)

    order = {key: index for index, key in enumerate(spec.order)}
    keys = sorted(
        (k for k, (_, lines) in collected.items() if lines),
        key=lambda k: (order.get(k, len(order)), list(collected).index(k)),
    )
    suppressed: list[str] = []
    sections: list[PlanSection] = []
    for key in keys:
        heading, lines = collected[key]
        if key in _ANCHOR_TYPES:
            entries = _build_entries(key, lines, grades=grades, suppressed=suppressed, ctx=ctx)
            style: Style = "entries"
        elif key in _TEXT_SECTIONS:
            entries = [PlanEntry(lines=[text for text, _ in lines])]
            style = "text"
        else:
            entries = [PlanEntry(lines=[text for text, _ in lines])]
            style = "bullets"
        if any(e.lines or e.title or e.subtitle for e in entries):
            sections.append(PlanSection(key=key, heading=heading, style=style, entries=entries))

    return Plan(
        template=template,
        name=_clean(contact.name) if contact else None,
        connections=header_connections(contact),
        sections=sections,
        suppressed=suppressed,
        experience_months=experience_months,
    )


def hard_fact_ids(resume: dict[str, Any]) -> list[str]:
    """Every fact id a resume cites, in order (useful for callers building facts_by_id)."""
    seen: list[str] = []
    lines = [resume.get("summary")] if resume.get("summary") else []
    for section in resume.get("sections") or []:
        lines.extend(section.get("bullets") or [])
    for line in lines:
        for fact_id in line.get("fact_ids") or []:
            if fact_id not in seen:
                seen.append(fact_id)
    return seen
