"""End-to-end PDF tests: RenderCV + Typst render, page limits, ATS round-trip, blocklist, header.

Needs the Typst compiler (RenderCV's ``full`` extra: ``typst`` and ``rendercv-fonts``). Without
it these tests are skipped locally and fail when ``CI`` is set; run them with
``uv run --with 'typst>=0.14.8' --with 'rendercv-fonts>=0.5.1' pytest tests/render``.

Set ``PROOFCV_RENDER_SAMPLES`` to a directory to keep the fixture PDFs (and a PNG of page 1
when pypdfium2 and Pillow are importable) for a visual review.
"""

from __future__ import annotations

import copy
import os
from datetime import date
from pathlib import Path

import pytest

try:
    import typst  # noqa: F401
except ImportError:
    # In CI the PDF path must be exercised: a missing compiler fails the run instead of
    # silently skipping page limits, the round-trip and the contact-in-header checks.
    if os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}:
        raise
    pytest.skip("Typst compiler (rendercv[full]) not installed", allow_module_level=True)

from app.domain import ContactInfo  # noqa: E402
from app.render import (  # noqa: E402
    PageLimitExceeded,
    ats_roundtrip,
    check_blocklist,
    choose_template,
    render_resume_pdf,
)
from app.render.plan import normalise  # noqa: E402

from .helpers import build_resume, contact_info  # noqa: E402
from .test_plan import FACTS, fact, line, resume  # noqa: E402

TODAY = date(2026, 12, 17)

CASES = [
    # (fixture, template, audience, experience months for choose_template)
    ("fresher_ananya", "fresher", "startup", 0),
    ("dev4y_rahul", "experienced", "startup", 65),
    ("dev4y_rahul", "gcc", "gcc", 65),
    ("gcc_manager_meera", "gcc", "gcc", 150),
]


def _save_sample(name: str, pdf: bytes) -> None:
    target = os.environ.get("PROOFCV_RENDER_SAMPLES")
    if not target:
        return
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.pdf").write_bytes(pdf)
    try:
        import pypdfium2  # noqa: PLC0415

        page = pypdfium2.PdfDocument(pdf)[0]
        page.render(scale=1.6).to_pil().save(out / f"{name}-page1.png")
    except Exception:  # noqa: S110 - the PNG is a review aid only
        pass


FIRST_HEADINGS = {"Summary", "Education", "Skills"}


def _header_and_body(text: str, headings: set[str]) -> tuple[str, str]:
    lines = text.splitlines()
    index = next(i for i, raw in enumerate(lines) if raw.strip() in headings)
    return "\n".join(lines[:index]), "\n".join(lines[index:])


@pytest.fixture(scope="module", params=CASES, ids=lambda c: f"{c[0]}-{c[1]}")
def rendered(request):
    slug, template, audience, months = request.param
    assert choose_template(months, audience) == template
    resume_dict, facts = build_resume(slug, template=template, audience=audience)
    contact = contact_info(slug)
    result = render_resume_pdf(resume_dict, facts, contact, template, today=TODAY)
    _save_sample(f"{slug}-{template}", result.pdf)
    return slug, template, resume_dict, facts, contact, result


def test_pdf_is_within_the_page_limit(rendered):
    _, template, _, _, _, result = rendered
    assert result.pdf.startswith(b"%PDF")
    assert 1 <= result.page_count <= (1 if template == "fresher" else 2)


def test_ats_roundtrip_passes(rendered):
    _, _, resume_dict, facts, _, result = rendered
    assert ats_roundtrip(resume_dict, facts, result.pdf) == []


def test_blocklist_is_clean(rendered):
    *_, result = rendered
    assert check_blocklist(result.text) == []


def test_contact_appears_only_in_the_header(rendered):
    _, _, resume_dict, _, contact, result = rendered
    header, body = _header_and_body(result.text, FIRST_HEADINGS)
    folded_header, folded_body = normalise(header), normalise(body)
    # The city is not checked in the body: colleges and employers legitimately name it.
    assert normalise(contact.city) in folded_header
    values = [contact.name, contact.email, contact.phone]
    values += [link.split("://", 1)[1].removeprefix("www.") for link in contact.links]
    for value in values:
        assert normalise(value) in folded_header
        assert normalise(value) not in folded_body
    assert "+91" in header


def test_hard_facts_printed_from_facts(rendered):
    slug, _, _, facts, _, result = rendered
    folded = normalise(result.text)
    expected = {
        "fresher_ananya": [
            "Software Developer Intern",
            "Ambar Fintech Labs Pvt Ltd",
            "CGPA 8.4/10",
        ],
        "dev4y_rahul": ["Backend Engineer", "Oct 2023 – Present", "Jul 2022 – Sep 2023"],
        "gcc_manager_meera": ["Engineering Manager", "Jun 2021 – Present", "Apr 2017 – Jun 2018"],
    }[slug]
    for value in expected:
        assert normalise(value) in folded
    # Rahul and Meera have more than 5 years: their grades are left off.
    if slug != "fresher_ananya":
        assert "cgpa" not in folded


def test_experienced_order_and_fresher_order(rendered):
    _, template, _, _, _, result = rendered
    lines = [raw.strip() for raw in result.text.splitlines()]
    heads = [h for h in lines if h in {"Education", "Skills", "Experience", "Internships"}]
    if template == "fresher":
        assert heads[:2] == ["Education", "Skills"]
    else:
        assert heads[:2] == ["Skills", "Experience"]
        assert heads.index("Experience") < heads.index("Education")


def test_roundtrip_reports_a_line_that_is_not_in_the_pdf(rendered):
    _, _, resume_dict, facts, _, result = rendered
    changed = copy.deepcopy(resume_dict)
    section = next(s for s in changed["sections"] if s["name"] == "Achievements")
    section["bullets"].append({"text": "A line the PDF never printed", "fact_ids": []})
    section["bullets"][-1]["fact_ids"] = section["bullets"][0]["fact_ids"]
    problems = ats_roundtrip(changed, facts, result.pdf)
    assert len(problems) == 1
    assert "section 'Achievements' is missing from the PDF text" in problems[0]
    assert "never printed" not in problems[0]  # messages carry positions, not resume text


def test_roundtrip_reports_wrong_section_order(rendered):
    _, template, resume_dict, facts, _, result = rendered
    other = "experienced" if template == "fresher" else "fresher"
    problems = ats_roundtrip(resume_dict, facts, result.pdf, template=other)
    assert any("out of order" in p for p in problems)


def test_render_result_repr_hides_contact(rendered):
    *_, contact, result = rendered
    assert contact.email not in repr(result)


# --------------------------------------------------------------------------- synthetic

# Wraps to two lines at the normal and the compact size.
LONG_BULLET = (
    "Delivered feature number {} for the merchant ledger service, with unit tests, integration "
    "tests, runbooks and written documentation handed over to the operations team"
)


def test_markup_characters_print_literally():
    nasty = (
        "Cut p95 latency by 40% (500ms -> 300ms) for C++/C# & Node.js *core* API_v2 [beta] "
        "<tag> $5 @team #fix -- ... \"quoted\" 'single' https://x.example.com/a//b = + ~ `x`"
    )
    facts = {**FACTS, "n": fact("n", "bullet", nasty)}
    r = resume(("Experience", [line(nasty, "n", "r2"), line("Item - with - dashes", "n", "r2")]))
    contact = ContactInfo(name="Asha Rao", email="asha_rao@example.com", city="Mysuru")
    result = render_resume_pdf(r, facts, contact, "experienced", today=TODAY)
    assert normalise(nasty) in normalise(result.text)
    assert ats_roundtrip(r, facts, result.pdf, template="experienced") == []


def test_page_limit_exceeded_raises_with_page_count():
    facts = dict(FACTS)
    bullets = []
    for i in range(70):
        text = LONG_BULLET.format(i)
        facts[f"x{i}"] = fact(f"x{i}", "bullet", text)
        bullets.append(line(text, f"x{i}", "r2"))
    r = resume(("Experience", bullets))
    with pytest.raises(PageLimitExceeded) as caught:
        render_resume_pdf(r, facts, None, "fresher", today=TODAY)
    assert caught.value.limit == 1
    assert caught.value.page_count > 1
    # The same resume is allowed on two pages for an experienced candidate if it fits.
    r2 = resume(("Experience", bullets[:45]))
    result = render_resume_pdf(r2, facts, None, "experienced", experience_months=90, today=TODAY)
    assert result.page_count == 2
    assert ats_roundtrip(r2, facts, result.pdf, template="experienced") == []


def test_max_pages_request_is_enforced():
    facts = dict(FACTS)
    bullets = []
    for i in range(45):
        text = LONG_BULLET.format(i)
        facts[f"x{i}"] = fact(f"x{i}", "bullet", text)
        bullets.append(line(text, f"x{i}", "r2"))
    with pytest.raises(PageLimitExceeded):
        render_resume_pdf(
            resume(("Experience", bullets)),
            facts,
            None,
            "experienced",
            max_pages=1,
            experience_months=90,
            today=TODAY,
        )


def test_summary_loose_lines_and_unknown_section_heading():
    facts = {**FACTS, "s": fact("s", "skill", "Go", skills=["Go"])}
    r = resume(
        ("Experience", [line("Writes Go services", "s"), line("Helped build refunds", "b1", "r2")]),
        ("Open Source & R/D", [line("Maintains a GST invoice checker", "b1")]),
        summary=line("Backend engineer in payments.", "r2"),
    )
    contact = ContactInfo(name="Asha Rao", phone="9000000099", city="Mysuru")
    result = render_resume_pdf(r, facts, contact, "gcc", today=TODAY)
    lines = [raw.strip() for raw in result.text.splitlines()]
    assert lines.index("Summary") < lines.index("Experience")
    assert lines.index("Experience") < lines.index("Additional Information")
    assert "Open Source & R/D" not in result.text  # free-text names are never printed
    assert "+91 90000 00099" in result.text
    assert ats_roundtrip(r, facts, result.pdf, template="gcc") == []


def test_roundtrip_agrees_with_a_render_given_explicit_experience_months():
    # The cited role alone spans under 5 years, so a plan rebuilt without experience_months
    # would print grades; the render was told 70 months and left them off.
    recent = fact(
        "rr",
        "role",
        "Engineer at Acme",
        organization="Acme",
        title="Engineer",
        start_date="2024-01",
        end_date=None,
    )
    facts = {**FACTS, "rr": recent}
    r = resume(
        ("Experience", [line("Helped build a UPI refund service in Go", "b1", "rr")]),
        ("Education", [line("B.E. in computer engineering", "e1")]),
    )
    result = render_resume_pdf(r, facts, None, "experienced", experience_months=70, today=TODAY)
    assert "cgpa" not in normalise(result.text)
    assert (
        ats_roundtrip(
            r, facts, result.pdf, template="experienced", experience_months=70, today=TODAY
        )
        == []
    )


@pytest.mark.parametrize("name", ["pcvtok00000x", "pcvtok00005x", 'Asha "pcvtok00001x" Rao'])
def test_contact_text_that_looks_like_a_token_prints_literally(name):
    contact = ContactInfo(name=name, email="asha@example.com", city="Mysuru")
    r = resume(("Experience", [line("Helped build a UPI refund service in Go", "b1", "r2")]))
    result = render_resume_pdf(r, FACTS, contact, "experienced", today=TODAY)
    assert normalise(name) in normalise(result.text)
    import io  # noqa: PLC0415

    from pypdf import PdfReader  # noqa: PLC0415

    assert PdfReader(io.BytesIO(result.pdf)).metadata.get("/Author") == name
