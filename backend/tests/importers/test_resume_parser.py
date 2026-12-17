"""Code-only parser (AI_PROVIDER=none): word-for-word draft facts, never invented ones."""

from __future__ import annotations

import io
import re

import pytest

from app.importers import import_braindump, import_resume_docx, import_resume_pdf
from app.importers.private import is_biodata_fact, is_private_fact
from app.importers.resume_parser import (
    CODE_CONFIDENCE,
    CODE_PARSER_WARNING,
    heading_section,
    parse_braindump,
    parse_resume,
)
from app.importers.scoring import score_source
from app.importers.text import collapse, quote_in
from tests.importers.conftest import (
    CANDIDATES,
    FakeProvider,
    cdir,
    contact_values,
    ground_truth,
    known_contact,
)

CASES = [
    (slug, kind)
    for slug in CANDIDATES
    for kind, name in (("pdf", "old_resume.pdf"), ("docx", "old_resume.docx"),
                       ("braindump", "braindump.txt"))
    if (cdir(slug) / "inputs" / name).is_file()
]  # fmt: skip
_CTC_RE = re.compile(r"(?i)\b(ctc|lpa|notice period|expected salary|current salary)\b")
_BIODATA_RE = re.compile(r"(?i)date of birth|\bdob\b|father|marital|religion")


def none_import(slug: str, kind: str):
    inputs = cdir(slug) / "inputs"
    provider = FakeProvider(unavailable=True)
    if kind == "braindump":
        text = (inputs / "braindump.txt").read_text(encoding="utf-8")
        return import_braindump(text, provider, contact=known_contact(slug))
    fn = import_resume_pdf if kind == "pdf" else import_resume_docx
    return fn((inputs / f"old_resume.{kind}").read_bytes(), provider)


@pytest.mark.parametrize("slug,kind", CASES)
def test_none_mode_yields_word_for_word_unverified_drafts(slug, kind):
    result = none_import(slug, kind)
    assert result.facts, "the code parser found no facts"
    assert CODE_PARSER_WARNING in result.warnings
    for fact in result.facts:
        assert fact["status"] == "unverified"
        assert fact["confidence"] == CODE_CONFIDENCE
        assert collapse(fact["text"]) == collapse(fact["source_quote"])
        assert quote_in(fact["source_quote"], result.source_text)


@pytest.mark.parametrize("slug,kind", CASES)
def test_none_mode_never_returns_contact_private_or_biodata(slug, kind):
    result = none_import(slug, kind)
    values = [v.lower() for v in contact_values(slug) if v]
    for fact in result.facts:
        blob = " ".join(str(fact.get(k) or "") for k in ("text", "source_quote")).lower()
        assert not any(v in blob for v in values)
        assert not _CTC_RE.search(blob)
        assert not _BIODATA_RE.search(blob)
        assert not is_private_fact(fact) and not is_biodata_fact(fact)


@pytest.mark.parametrize("slug,kind", [c for c in CASES if c[1] != "braindump"])
def test_none_mode_resume_facts_all_match_the_answer_key(slug, kind):
    """On the resumes every draft states a claim of the answer key (no unmatched facts)."""
    result = none_import(slug, kind)
    score = score_source(kind, result.facts, ground_truth(slug)["facts"], result.source_text)
    assert not score.invented and not score.bad_quote and not score.bad_metric
    assert len(score.found) / score.expected >= 0.8  # recall on the answer key


@pytest.mark.parametrize("slug", CANDIDATES)
def test_none_mode_braindump_recall(slug):
    result = none_import(slug, "braindump")
    score = score_source("braindump", result.facts, ground_truth(slug)["facts"], result.source_text)
    assert not score.bad_quote and not score.bad_metric and not score.invented
    # Notes to the writer are dropped (strict honesty over recall), so recall is ~30%.
    assert len(score.found) >= 0.25 * score.expected


def test_headings():
    assert heading_section("WORK EXPERIANCE / INTERNSHIP") == "experience"
    assert heading_section("Academic Projects") == "projects"
    assert heading_section("ACADEMIC QUALIFICATION") == "education"
    assert heading_section("Technical Skills:") == "skills"
    assert heading_section("POSITIONS OF RESPONSIBILITY") == "positions"
    assert heading_section("Achievements & Awards") == "awards"
    assert heading_section("PERSONAL DETAILS") == "ignore"
    assert heading_section("DECLARATION") == "ignore"
    assert heading_section("Project : Payments Platform") is None
    assert heading_section("Worked on payments.") is None


MESSY = """Kiran Rao
EXPERIENCE
Software Engineer, Acme Pvt Ltd | Jun 2021 - Present
- Built the billing API in Go
  for 3 enterprise clients.
- Reduced build time by 40%.
Zentra | Engineer | 2019-2021
Wrote data pipelines in Python
SKILLS
Languages : Go, Python | Tools : Docker, Git Total Exp. : 5 Yrs
EDUCATION
B.Tech CSE, Coastal Institute of Technology, 2015 - 2019
CGPA: 8.1
PERSONAL DETAILS
Date of Birth : 01/01/1997
Father's Name : Ravi Rao
DECLARATION
I hereby declare that the above is true.
"""


def by_type(facts, ftype):
    return [f["text"] for f in facts if f["type"] == ftype]


def test_role_lines_bullets_and_wrapped_lines():
    facts = parse_resume(MESSY)
    roles = [f for f in facts if f["type"] == "role"]
    assert roles[0]["text"] == "Software Engineer, Acme Pvt Ltd | Jun 2021 - Present"
    assert roles[0]["title"] == "Software Engineer"
    assert roles[0]["organization"] == "Acme Pvt Ltd"
    assert roles[0]["start_date"] == "2021-06" and roles[0]["end_date"] is None
    assert roles[1]["text"] == "Zentra | Engineer | 2019-2021"
    assert roles[1]["start_date"] is None  # a year alone: the month is never guessed
    bullets = by_type(facts, "bullet")
    assert "Built the billing API in Go for 3 enterprise clients." in bullets  # wrap joined
    assert "Reduced build time by 40%." in bullets
    assert "Wrote data pipelines in Python" in bullets  # no bullet glyph
    for f in facts:
        assert quote_in(f["source_quote"], MESSY)


def test_skills_split_and_two_column_snapshot_dropped():
    skills = by_type(parse_resume(MESSY), "skill")
    assert skills == ["Go", "Python", "Docker", "Git"]


def test_education_joins_grade_line_and_biodata_ignored():
    facts = parse_resume(MESSY)
    assert by_type(facts, "education") == [
        "B.Tech CSE, Coastal Institute of Technology, 2015 - 2019 CGPA: 8.1"
    ]
    blob = " ".join(f["text"] for f in facts)
    assert "Ravi" not in blob and "1997" not in blob and "declare" not in blob


def test_all_caps_headings_and_flattened_table():
    text = (
        "EDUCATIONAL QUALIFICATIONS\nCourse Institute Year Marks\n"
        "B.E. Mech Deccan College of Engineering 2018 72%\n"
        "ACHIEVEMENTS\nWinner, State Robotics Challenge 2017\n"
        "HOBBIES\nReading novels and cricket\n"
    )
    facts = parse_resume(text)
    assert by_type(facts, "education") == ["B.E. Mech Deccan College of Engineering 2018 72%"]
    assert by_type(facts, "award") == ["Winner, State Robotics Challenge 2017"]
    assert not any("cricket" in f["text"] for f in facts)


def test_two_column_text_order_never_mixes_columns_into_one_fact():
    # pypdf reads a two-column skills box row by row: "Languages : Java Domain : BFSI".
    text = "TECHNICAL SKILLS\nLanguages : Java, SQL Domain : BFSI, Insurance\n"
    assert by_type(parse_resume(text), "skill") == ["Java", "SQL"]


def test_header_block_and_objective_are_skipped():
    text = (
        "Kiran Rao\nBackend Developer\nOBJECTIVE\nSeeking a challenging role in a reputed "
        "organisation.\nSKILLS\nJava\n"
    )
    assert [f["text"] for f in parse_resume(text)] == ["Java"]


def test_braindump_one_fact_per_sentence_with_a_verb():
    text = (
        "=== acme ===\nkafka - used kafka for consuming payment events at work. small team\n"
        "what to cut?\n"
    )
    assert [f["text"] for f in parse_braindump(text)] == [
        "used kafka for consuming payment events at work."
    ]


def _docx(text: str) -> bytes:
    import docx

    doc = docx.Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_docx_none_mode_routes_ctc_and_drops_contact():
    text = (
        "Kiran Rao\nkiran.rao@example.com | +91 90000 00011\nEXPERIENCE\n"
        "Software Engineer, Acme Pvt Ltd | Jun 2021 - Present\n- Built the billing API in Go.\n"
        "Current CTC : 12 LPA\nNotice Period : 30 days\n"
    )
    result = import_resume_docx(_docx(text), FakeProvider(unavailable=True))
    texts = [f["text"] for f in result.facts]
    assert "Built the billing API in Go." in texts
    assert not any("example.com" in t or "90000" in t or "LPA" in t for t in texts)
    assert result.private_answers


@pytest.mark.parametrize(
    "sentence",
    [
        'pls dont write "led" anywhere, arjun will see it lol',
        "old cv says 2019, linkedin says Mar 2020.",
        "this was early 2024.",
        "client was an insurance company.",
        "didnt set up the cluster, platform team owns that.",
        "joined Jun 2021 as Engineering Manager.",
        "which one should i put??",
    ],
)
def test_braindump_drops_notes_to_the_writer(sentence):
    assert parse_braindump(sentence) == []


def test_braindump_keeps_short_fact_with_number_or_candidate():
    text = "i review PRs for 2 juniors.\ngot star performer award in 2016"
    assert [f["text"] for f in parse_braindump(text)] == [
        "i review PRs for 2 juniors.",
        "got star performer award in 2016",
    ]


def test_education_month_year_range_sets_dates_but_bare_year_does_not():
    text = "EDUCATION\nB.Tech, XYZ Institute, Jul 2013 - May 2017, CGPA: 8.1\n"
    edu = [f for f in parse_resume(text) if f["type"] == "education"]
    assert edu and edu[0]["start_date"] == "2013-07" and edu[0]["end_date"] == "2017-05"
    text = "EDUCATION\nB.Tech, XYZ Institute, 2017, CGPA: 8.1\n"
    edu = [f for f in parse_resume(text) if f["type"] == "education"]
    assert edu and edu[0]["end_date"] is None
