"""The three resume templates and the rule that picks one (CLAUDE.md, Indian resume conventions).

All three are single column with standard headings and real text. They differ in section order,
page limit and whether grades are printed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

TemplateName = Literal["fresher", "experienced", "gcc"]

# Under this much full-time experience the candidate is a fresher (education leads).
FRESHER_MAX_MONTHS = 12
# "1 page for freshers and under 3 years": below this the page limit is 1 whatever the template.
ONE_PAGE_BELOW_MONTHS = 36
# "Grades optional after 5 years": the experienced templates drop them from here on.
GRADES_DROPPED_FROM_MONTHS = 60

GCC_AUDIENCES = frozenset({"gcc", "mnc"})


@dataclass(frozen=True)
class TemplateSpec:
    name: TemplateName
    max_pages: int
    # Canonical section keys in display order. Sections not listed (unknown names) go last.
    order: tuple[str, ...]
    # Whether grades (CGPA, %) may be dropped once experience reaches GRADES_DROPPED_FROM_MONTHS.
    drop_grades_when_senior: bool


TEMPLATES: dict[str, TemplateSpec] = {
    "fresher": TemplateSpec(
        name="fresher",
        max_pages=1,
        order=(
            "summary",
            "education",
            "skills",
            "projects",
            "internships",
            "experience",
            "certifications",
            "achievements",
            "positions",
            "languages",
        ),
        drop_grades_when_senior=False,
    ),
    "experienced": TemplateSpec(
        name="experienced",
        max_pages=2,
        order=(
            "summary",
            "skills",
            "experience",
            "internships",
            "projects",
            "education",
            "certifications",
            "achievements",
            "positions",
            "languages",
        ),
        drop_grades_when_senior=True,
    ),
    # GCCs and MNCs: skills early (in the job's exact spelling, as written by tailoring), clear
    # dates, certifications ahead of education because these employers screen on them.
    "gcc": TemplateSpec(
        name="gcc",
        max_pages=2,
        order=(
            "summary",
            "skills",
            "experience",
            "internships",
            "projects",
            "certifications",
            "education",
            "achievements",
            "positions",
            "languages",
        ),
        drop_grades_when_senior=True,
    ),
}


def choose_template(experience_months: int, audience: str) -> str:
    """Pick the template for a candidate.

    Freshers (under 12 months of full-time work) always get ``fresher``: education leads. Others
    get ``gcc`` for a GCC or MNC audience and ``experienced`` for startups and government.
    """
    if experience_months < FRESHER_MAX_MONTHS:
        return "fresher"
    if audience.strip().lower() in GCC_AUDIENCES:
        return "gcc"
    return "experienced"


def page_limit(template: str, experience_months: int, max_pages: int | None = None) -> int:
    """The most pages a resume may have: the template's limit, 1 under 3 years, and the request."""
    limit = TEMPLATES[template].max_pages
    if experience_months < ONE_PAGE_BELOW_MONTHS:
        limit = 1
    if max_pages is not None:
        limit = min(limit, max(1, int(max_pages)))
    return limit


def show_grades(template: str, experience_months: int) -> bool:
    spec = TEMPLATES[template]
    return not (spec.drop_grades_when_senior and experience_months >= GRADES_DROPPED_FROM_MONTHS)
