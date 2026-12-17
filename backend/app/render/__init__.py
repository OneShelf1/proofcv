"""Resume rendering: RenderCV + Typst to PDF, the ATS round-trip and the blocklist.

Public interface::

    render_resume_pdf(resume, facts_by_id, contact, template, *, max_pages=None,
                      experience_months=None, today=None) -> RenderResult(pdf, page_count, text)
    choose_template(experience_months, audience) -> "fresher" | "experienced" | "gcc"
    ats_roundtrip(resume, facts_by_id, pdf, *, template=None, experience_months=None,
                  today=None) -> list[str]                                     # [] = pass
    check_blocklist(text) -> list[str]                                        # [] = clean

Hard facts (names, employers, titles, dates, degrees, grades) come from ``facts_by_id`` and
``contact``, never from bullet text. Contact details are used only inside the render call and
never logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.domain import ContactInfo

from .checks import ats_roundtrip, check_blocklist, extract_text
from .errors import PageLimitExceeded, RenderError, RendererUnavailable, UnverifiedFactError
from .plan import Plan, build_plan
from .templates import TEMPLATES, choose_template, page_limit
from .typst_backend import RENDERER_VERSION, render_plan, typst_source

__all__ = [
    "RENDERER_VERSION",
    "TEMPLATES",
    "PageLimitExceeded",
    "Plan",
    "RenderError",
    "RenderResult",
    "RendererUnavailable",
    "UnverifiedFactError",
    "ats_roundtrip",
    "build_plan",
    "check_blocklist",
    "choose_template",
    "extract_text",
    "render_resume_pdf",
    "typst_source",
]


@dataclass(frozen=True)
class RenderResult:
    pdf: bytes
    page_count: int
    text: str  # pypdf-extracted text, contact header included: never log it

    def __repr__(self) -> str:  # keep contact details out of reprs and tracebacks
        return f"RenderResult(pdf=<{len(self.pdf)} bytes>, page_count={self.page_count})"


def render_resume_pdf(
    resume: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    contact: ContactInfo | None,
    template: str,
    *,
    max_pages: int | None = None,
    experience_months: int | None = None,
    today: date | None = None,
) -> RenderResult:
    """Render a stored resume to PDF.

    ``resume`` is the contract ``Resume`` shape (``summary`` and ``sections`` are used).
    ``facts_by_id`` must hold every cited fact; a line citing an unknown, unverified or private
    fact raises :class:`UnverifiedFactError`. ``experience_months`` (full-time) defaults to the
    span of the role facts cited under Experience; it sets the page limit (1 page under 3 years)
    and whether grades are printed (dropped from 5 years on the experienced templates).

    If the normal layout is over the page limit, a compact layout is tried once; if that is
    still over, :class:`PageLimitExceeded` is raised with the page count.
    """
    plan = build_plan(
        resume, facts_by_id, contact, template, experience_months=experience_months, today=today
    )
    limit = page_limit(template, plan.experience_months, max_pages)
    page_count = 0
    for compact in (False, True):
        pdf = render_plan(plan, compact=compact, today=today)
        text, page_count = extract_text(pdf)
        if page_count <= limit:
            return RenderResult(pdf=pdf, page_count=page_count, text=text)
    raise PageLimitExceeded(page_count=page_count, limit=limit)
