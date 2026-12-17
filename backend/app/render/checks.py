"""Checks on a rendered resume: the ATS round-trip and the "never on the resume" blocklist."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

from .blocklist import check_blocklist
from .errors import RenderError
from .plan import Plan, PlanSection, build_plan, normalise
from .templates import TEMPLATES

__all__ = ["ats_roundtrip", "check_blocklist", "extract_text", "roundtrip_plan"]


def extract_text(pdf: bytes) -> tuple[str, int]:
    """Text of every page (pages joined by newlines) and the page count, via pypdf."""
    from pypdf import PdfReader  # noqa: PLC0415

    try:
        reader = PdfReader(io.BytesIO(pdf))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:  # pypdf raises many error types on a broken file
        raise RenderError("could not read the PDF") from exc
    return "\n".join(pages), len(pages)


def _expected_items(sections: list[PlanSection]) -> list[tuple[str, str, str]]:
    """(heading, what, text) for everything the round-trip must find, in printed order."""
    items: list[tuple[str, str, str]] = []
    for section in sections:
        items.append((section.heading, "section heading", section.heading))
        bullet_no = 0
        for entry_no, entry in enumerate(section.entries, start=1):
            if entry.title:
                items.append((section.heading, f"entry {entry_no} title", entry.title))
            if entry.subtitle:
                items.append((section.heading, f"entry {entry_no} organisation", entry.subtitle))
            if entry.date:
                items.append((section.heading, f"entry {entry_no} date", entry.date))
            if entry.detail:
                items.append((section.heading, f"entry {entry_no} grades", entry.detail))
            for line in entry.lines:
                bullet_no += 1
                items.append((section.heading, f"line {bullet_no}", line))
    return items


def _heading_offsets(text: str) -> tuple[str, dict[str, list[int]]]:
    """Folded text and, for each folded line, every offset at which it starts as a whole line."""
    folded_parts: list[str] = []
    offsets: dict[str, list[int]] = {}
    position = 0
    for raw in text.splitlines():
        folded = normalise(raw)
        if folded:
            offsets.setdefault(folded, []).append(position)
        folded_parts.append(folded)
        position += len(folded)
    return "".join(folded_parts), offsets


def ats_roundtrip(
    resume: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    pdf: bytes,
    *,
    template: str | None = None,
    experience_months: int | None = None,
    today: date | None = None,
) -> list[str]:
    """Problems found reading the PDF back as an ATS would (empty list = pass).

    The text is extracted with pypdf. Every section heading (as a line of its own), every entry
    title, organisation and date, and every printed line must appear, in the printed order.
    Lines left out because they only restated their entry header are not expected.

    ``template`` defaults to ``resume["template"]`` when that names a known template; with no
    known template, section order is taken from the PDF and only the order inside each section
    is checked. Problem messages name sections and positions only, never resume text.

    Pass the same ``experience_months`` and ``today`` that ``render_resume_pdf`` was given:
    they decide whether grades are printed and how open-ended role dates read, so the plan
    rebuilt here matches the one that was rendered.
    """
    if template is None and resume.get("template") in TEMPLATES:
        template = resume["template"]
    plan = build_plan(
        resume,
        facts_by_id,
        None,
        template or "experienced",
        experience_months=experience_months,
        today=today,
    )
    return roundtrip_plan(plan, pdf, check_section_order=template is not None)


def roundtrip_plan(plan: Plan, pdf: bytes, *, check_section_order: bool = True) -> list[str]:
    """The round-trip against an already built plan (e.g. the one a render used)."""
    try:
        text, _ = extract_text(pdf)
    except RenderError:
        return ["the PDF could not be read"]
    if not text.strip():
        return ["the PDF has no extractable text"]

    template = plan.template if check_section_order else None
    sections = list(plan.sections)
    folded, line_offsets = _heading_offsets(text)

    problems: list[str] = []
    # Where each heading sits, taking line-level matches in document order.
    heading_at: dict[str, int] = {}
    for section in sections:
        starts = line_offsets.get(normalise(section.heading), [])
        used = set(heading_at.values())
        start = next((s for s in starts if s not in used), None)
        if start is None:
            problems.append(f"section heading '{section.heading}' is not a line of its own")
        else:
            heading_at[section.heading] = start

    if template is None:
        # Section order comes from the PDF; check each section's contents in that order.
        sections.sort(key=lambda s: heading_at.get(s.heading, 1 << 30))
    else:
        found = [s.heading for s in sections if s.heading in heading_at]
        if found != sorted(found, key=lambda h: heading_at[h]):
            problems.append(f"section headings are out of order for template '{template}'")

    cursor = 0
    for heading, what, value in _expected_items(sections):
        needle = normalise(value)
        if not needle:
            continue
        if what == "section heading":
            # Contents are searched from their own heading on (heading order is checked above).
            if heading in heading_at:
                cursor = heading_at[heading] + len(needle)
            continue
        position = folded.find(needle, cursor)
        if position >= 0:
            cursor = position + len(needle)
        elif folded.find(needle) >= 0:
            problems.append(f"{what} of section '{heading}' is out of order")
        else:
            problems.append(f"{what} of section '{heading}' is missing from the PDF text")
    return problems
