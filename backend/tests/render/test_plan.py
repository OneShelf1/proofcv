"""Pure tests for template choice, the layout plan and the blocklist (no Typst needed)."""

from __future__ import annotations

from datetime import date

import pytest

from app.domain import ContactInfo
from app.render import UnverifiedFactError, build_plan, check_blocklist, choose_template
from app.render.plan import (
    education_date,
    experience_months_from_roles,
    format_phone,
    grade,
    header_connections,
)
from app.render.templates import page_limit, show_grades
from app.render.typst_backend import escape_typst_markup

TODAY = date(2026, 12, 17)


def fact(fid: str, type_: str, text: str, **fields) -> dict:
    base = {
        "id": fid,
        "type": type_,
        "text": text,
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": [],
        "status": "verified",
        "visibility": "resume",
        "evidence": None,
    }
    base.update(fields)
    return base


def resume(*sections, summary=None) -> dict:
    return {
        "summary": summary,
        "sections": [{"name": name, "bullets": bullets} for name, bullets in sections],
    }


def line(text: str, *ids: str) -> dict:
    return {"text": text, "fact_ids": list(ids)}


ROLE_OLD = fact(
    "r1",
    "role",
    "Associate Engineer at Kestrel Payments",
    organization="Kestrel Payments",
    title="Associate Engineer",
    start_date="2019-07",
    end_date="2021-06",
)
ROLE_NEW = fact(
    "r2",
    "role",
    "Software Engineer at Kestrel Payments",
    organization="Kestrel Payments",
    title="Software Engineer",
    start_date="2021-07",
    end_date=None,
)
BULLET = fact("b1", "bullet", "Helped build a UPI refund service in Go", organization="Kestrel")
EDU = fact(
    "e1",
    "education",
    "B.E. Computer Engineering, Savitri College of Engineering, Pune, 2015-19, CGPA 8.1",
    organization="Savitri College of Engineering",
    title="B.E. Computer Engineering",
    metrics=[{"value": 8.1, "unit": "CGPA"}],
)
FACTS = {f["id"]: f for f in (ROLE_OLD, ROLE_NEW, BULLET, EDU)}


# --------------------------------------------------------------------------- templates


@pytest.mark.parametrize(
    ("months", "audience", "expected"),
    [
        (0, "startup", "fresher"),
        (11, "gcc", "fresher"),
        (12, "startup", "experienced"),
        (50, "government", "experienced"),
        (50, "gcc", "gcc"),
        (150, "MNC", "gcc"),
    ],
)
def test_choose_template(months, audience, expected):
    assert choose_template(months, audience) == expected


def test_page_limits():
    assert page_limit("fresher", 0) == 1
    assert page_limit("experienced", 20) == 1  # under 3 years: 1 page
    assert page_limit("experienced", 40) == 2
    assert page_limit("gcc", 140, max_pages=1) == 1
    assert page_limit("gcc", 140, max_pages=5) == 2


def test_grades_dropped_only_after_five_years_on_experienced_templates():
    assert show_grades("fresher", 200)
    assert show_grades("experienced", 59)
    assert not show_grades("experienced", 60)
    assert not show_grades("gcc", 100)


# --------------------------------------------------------------------------- hard facts


def test_hard_facts_come_from_the_cited_fact_not_the_bullet_text():
    # The bullet text claims a bigger title, another employer and other dates: none of that may
    # reach the entry header, which is built from the role fact.
    r = resume(("Experience", [line("Lead Architect at Globex, 2010-2024", "b1", "r2")]))
    plan = build_plan(r, FACTS, None, "experienced", today=TODAY)
    entry = plan.sections[0].entries[0]
    assert (entry.title, entry.subtitle, entry.date) == (
        "Software Engineer",
        "Kestrel Payments",
        "Jul 2021 – Present",
    )
    assert entry.lines == ["Lead Architect at Globex, 2010-2024"]


def test_experience_is_newest_first_and_restatements_are_not_repeated():
    r = resume(
        (
            "Work Experience",
            [
                line("Associate Engineer at Kestrel Payments", "r1"),
                line("Fixed production bugs", "r1"),
                line("Helped build a UPI refund service in Go", "b1", "r2"),
            ],
        )
    )
    plan = build_plan(r, FACTS, None, "experienced", today=TODAY)
    section = plan.sections[0]
    assert section.heading == "Experience"
    assert [e.title for e in section.entries] == ["Software Engineer", "Associate Engineer"]
    assert section.entries[1].lines == ["Fixed production bugs"]
    assert plan.suppressed == ["Associate Engineer at Kestrel Payments"]


@pytest.mark.parametrize("bad", ["missing", "unverified", "rejected", "private"])
def test_lines_citing_unusable_facts_are_refused(bad):
    facts = dict(FACTS)
    if bad != "missing":
        facts["x"] = fact("x", "bullet", "Something", status="verified")
        if bad == "private":
            facts["x"]["visibility"] = "private"
        else:
            facts["x"]["status"] = bad
    r = resume(("Experience", [line("Something", "x", "r2")]))
    with pytest.raises(UnverifiedFactError):
        build_plan(r, facts, None, "experienced", today=TODAY)


def test_line_without_fact_ids_is_refused():
    with pytest.raises(UnverifiedFactError):
        build_plan(resume(("Skills", [line("Go")])), FACTS, None, "fresher", today=TODAY)
    with pytest.raises(UnverifiedFactError):
        build_plan(resume(summary=line("Engineer")), FACTS, None, "fresher", today=TODAY)


def test_section_order_follows_the_template():
    r = resume(
        ("Experience", [line("Helped build a UPI refund service in Go", "b1", "r2")]),
        ("Education", [line("B.E.", "e1")]),
        ("Technical Skills", [line("Go", "b1")]),
        summary=line("Engineer in payments.", "r2"),
    )
    fresher = build_plan(r, FACTS, None, "fresher", today=TODAY)
    experienced = build_plan(r, FACTS, None, "experienced", today=TODAY)
    assert [s.heading for s in fresher.sections] == ["Summary", "Education", "Skills", "Experience"]
    assert [s.heading for s in experienced.sections] == [
        "Summary",
        "Skills",
        "Experience",
        "Education",
    ]


def test_forbidden_sections_are_never_printed():
    r = resume(
        ("Declaration", [line("I hereby declare", "b1")]),
        ("References", [line("Available on request", "b1")]),
        ("Personal Details", [line("Something", "b1")]),
        ("Hobbies", [line("Chess", "b1")]),
    )
    plan = build_plan(r, FACTS, None, "fresher", today=TODAY)
    assert [s.heading for s in plan.sections] == ["Interests"]


def test_education_grade_and_years_from_the_fact():
    r = resume(("Education", [line("B.E. in computer engineering", "e1")]))
    junior = build_plan(r, FACTS, None, "experienced", experience_months=30, today=TODAY)
    senior = build_plan(r, FACTS, None, "experienced", experience_months=80, today=TODAY)
    fresher = build_plan(r, FACTS, None, "fresher", experience_months=80, today=TODAY)
    entry = junior.sections[0].entries[0]
    assert (entry.title, entry.subtitle, entry.date, entry.detail) == (
        "B.E. Computer Engineering",
        "Savitri College of Engineering",
        "2015 – 2019",
        "CGPA 8.1",
    )
    assert senior.sections[0].entries[0].detail is None
    assert fresher.sections[0].entries[0].detail == "CGPA 8.1"


def test_experience_months_default_from_cited_roles():
    r = resume(("Experience", [line("x", "r1"), line("y", "r2")]))
    plan = build_plan(r, FACTS, None, "experienced", today=TODAY)
    # Jul 2019 to Dec 2026 inclusive, no gap: 90 months.
    assert plan.experience_months == 90


def test_experience_months_skip_internships_and_overlaps():
    roles = [
        fact("a", "role", "", title="Software Intern", start_date="2018-01", end_date="2018-06"),
        fact("b", "role", "", title="Engineer", start_date="2020-01", end_date="2020-12"),
        fact("c", "role", "", title="Engineer", start_date="2020-06", end_date="2021-03"),
    ]
    assert experience_months_from_roles(roles, TODAY) == 15


def test_helpers():
    assert grade({"value": 8.4, "unit": "CGPA/10"}) == "CGPA 8.4/10"
    assert grade({"value": 86.5, "unit": "%"}) == "86.5%"
    assert grade({"value": 84.0, "unit": "percent"}) == "84%"
    assert grade({"value": 12, "unit": "weeks"}) is None
    assert education_date({"text": "B.Tech, 2022-26", "start_date": None}) == "2022 – 2026"
    assert education_date({"text": "HSC, State Board, 2022, 86.50%"}) == "2022"
    assert education_date({"start_date": "2018-08", "end_date": "2022-05"}) == "2018 – 2022"
    assert format_phone("9000000042") == "+91 90000 00042"
    assert format_phone("09000000042") == "+91 90000 00042"
    assert format_phone("+91 90000 00042") == "+91 90000 00042"


def test_header_has_only_contactinfo_fields_in_order():
    contact = ContactInfo(
        name="Asha Rao",
        email="asha.rao@example.com",
        phone="9000000099",
        city="Mysuru",
        links=("https://github.com/asha-fixture", "https://www.linkedin.com/in/asha-fixture/"),
    )
    texts = [c.text for c in header_connections(contact)]
    assert texts == [
        "Mysuru",
        "+91 90000 00099",
        "asha.rao@example.com",
        "linkedin.com/in/asha-fixture",
        "github.com/asha-fixture",
    ]
    assert header_connections(None) == []


# --------------------------------------------------------------------------- blocklist


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Current CTC: 12 LPA", "CTC"),
        ("Expected 18 LPA", "LPA"),
        ("Notice period: 60 days", "notice period"),
        ("Date of Birth: 01/01/2000", "date of birth"),
        ("DOB - 1 Jan 2000", "date of birth"),
        ("Father's Name: Someone", "father"),
        ("Marital Status: Single", "marital"),
        ("Religion: Any", "religion"),
        ("Gender: Female", "gender"),
        ("Date-of-Birth: 1/1/2000", "date of birth"),
        ("Born on 1 Jan 2000", "date of birth"),
        ("Birthdate 01.01.2000", "date of birth"),
        ("Notice-period: 30 days", "notice period"),
        ("Sex: Female", "gender"),
        ("Current salary: 12 lakhs per annum", "CTC"),
        ("Current salary: 12 lakhs per annum", "LPA"),
        ("Expected package 20", "CTC"),
        ("S/o Ramesh Kumar", "father"),
        ("D/O Ramesh Kumar", "father"),
        ("Mother's name: Someone", "father"),
        ("Husband's name: Someone", "marital"),
        ("W/o Ramesh Kumar", "marital"),
        ("Spouse name - Someone", "marital"),
        ("Declaration\nI hereby declare that the above is true.", "declaration"),
        ("Photo: attached", "photo"),
        ("Passport size photograph", "photo"),
    ],
)
def test_blocklist_flags(text, label):
    assert label in check_blocklist(text)


def test_blocklist_clean_text():
    text = (
        "Built a CNN model to detect crop leaf diseases from photos with 91% accuracy\n"
        "Reduced p95 latency from 800ms to 300ms\nPhotography club member\n"
        "Migrated 40 services w/o downtime\nCut infra spend by 12 lakh a year\n"
        "Built an I/O scheduler and a payroll salary-slip generator"
    )
    assert check_blocklist(text) == []


def test_typst_escaping_neutralises_markup():
    escaped = escape_typst_markup("a*b_c #x $y @z <l> //c")
    for raw in ("*", "_", "#", "$", "@", "<", ">", "/"):
        assert f"\\{raw}" in escaped


# --------------------------------------------------------------------------- review fixes


def _entries(plan, heading):
    section = next(s for s in plan.sections if s.heading == heading)
    return [(e.title, e.subtitle, e.date, e.lines) for e in section.entries]


def test_two_roles_at_one_employer_do_not_swap_their_work():
    kafka = fact(
        "k",
        "bullet",
        "Led migration to Kafka in 2023",
        organization="Kestrel Payments",
        start_date="2023-02",
    )
    undated = fact("u", "bullet", "Ran on-call rotations", organization="Kestrel Payments")
    facts = {**FACTS, "k": kafka, "u": undated}
    r = resume(
        (
            "Experience",
            [
                line("Fixed production bugs", "r1"),  # the older role is built first
                line("Led migration to Kafka in 2023", "k"),
                line("Ran on-call rotations", "u"),
                line("Helped build a UPI refund service in Go", "b1", "r2"),
            ],
        )
    )
    plan = build_plan(r, facts, None, "experienced", today=TODAY)
    entries = _entries(plan, "Experience")
    # The dated bullet sits inside exactly one role's range (the current one): it goes there.
    assert (
        "Software Engineer",
        "Kestrel Payments",
        "Jul 2021 – Present",
        ["Led migration to Kafka in 2023", "Helped build a UPI refund service in Go"],
    ) in entries
    assert (
        "Associate Engineer",
        "Kestrel Payments",
        "Jul 2019 – Jun 2021",
        ["Fixed production bugs"],
    ) in entries
    # The undated bullet could belong to either role: it gets its own entry, headed only by the
    # employer its own fact names, never a guessed title or dates.
    assert (None, "Kestrel Payments", None, ["Ran on-call rotations"]) in entries


def test_bullet_in_two_overlapping_roles_is_not_attached():
    a = fact(
        "a",
        "role",
        "",
        organization="Acme",
        title="Engineer",
        start_date="2020-01",
        end_date="2022-12",
    )
    b = fact(
        "b",
        "role",
        "",
        organization="Acme",
        title="Team Lead",
        start_date="2021-06",
        end_date="2023-06",
    )
    bullet = fact("x", "bullet", "Shipped search", organization="Acme", start_date="2022-01")
    facts = {f["id"]: f for f in (a, b, bullet)}
    r = resume(("Experience", [line("A", "a"), line("B", "b"), line("Shipped search", "x")]))
    entries = _entries(build_plan(r, facts, None, "experienced", today=TODAY), "Experience")
    assert (None, "Acme", "Jan 2022", ["Shipped search"]) in entries
    assert all("Shipped search" not in e[3] for e in entries if e[0])


def test_non_role_fact_heading_a_role_entry_never_prints_present():
    award = fact(
        "a",
        "award",
        "Won Smart India Hackathon",
        organization="Govt of India",
        title="Smart India Hackathon winner",
        start_date="2019-03",
    )
    r = resume(("Experience", [line("Won Smart India Hackathon", "a")]))
    plan = build_plan(r, {**FACTS, "a": award}, None, "experienced", today=TODAY)
    assert _entries(plan, "Experience") == [
        ("Smart India Hackathon winner", "Govt of India", "Mar 2019", ["Won Smart India Hackathon"])
    ]


def test_older_role_with_no_end_date_is_not_present_and_not_counted_to_today():
    old = fact(
        "r0",
        "role",
        "Engineer at Old Co",
        organization="Old Co",
        title="Engineer",
        start_date="2015-01",
        end_date=None,
    )
    facts = {**FACTS, "r0": old}
    r = resume(("Experience", [line("did things", "b1", "r2"), line("old things", "r0")]))
    plan = build_plan(r, facts, None, "experienced", today=TODAY)
    dates = [(e[0], e[2]) for e in _entries(plan, "Experience")]
    assert dates == [("Software Engineer", "Jul 2021 – Present"), ("Engineer", "Jan 2015")]
    # Jul 2021 to Dec 2026 is 66 months; the older role counts only its known start month.
    assert plan.experience_months == 67


def test_newest_role_with_no_end_is_current_even_when_text_of_older_says_till_date():
    stale = fact(
        "s",
        "role",
        "Software Engineer at Nilgiri, 'Till Date'",
        organization="Nilgiri",
        title="Software Engineer",
        start_date="2022-07",
    )
    newest = fact(
        "n",
        "role",
        "Backend Engineer at Rupeeline",
        organization="Rupeeline",
        title="Backend Engineer",
        start_date="2023-10",
    )
    facts = {f["id"]: f for f in (stale, newest)}
    r = resume(("Experience", [line("x", "s"), line("y", "n")]))
    dates = [e[2] for e in _entries(build_plan(r, facts, None, "gcc", today=TODAY), "Experience")]
    assert dates == ["Oct 2023 – Present", "Jul 2022"]


def test_education_line_without_education_fact_prints_no_grade():
    perf = fact(
        "p",
        "bullet",
        "Cut latency by 40% at Kestrel",
        organization="Kestrel Payments",
        metrics=[{"value": 40, "unit": "%"}],
    )
    r = resume(("Education", [line("Cut latency by 40% at Kestrel", "p")]))
    plan = build_plan(r, {**FACTS, "p": perf}, None, "fresher", today=TODAY)
    entry = plan.sections[0].entries[0]
    assert entry.detail is None
    assert entry.date is None  # no years read out of a non-education fact's text


@pytest.mark.parametrize(
    "name",
    [
        "Self Declaration",
        "Declarations",
        "Personal Info",
        "Hobbies & Personal Details",
        "Date of Birth: 01-01-2000",
        "Family Background",
        "Current CTC",
        "Notice-period",
    ],
)
def test_forbidden_or_blocklisted_section_names_are_dropped(name):
    r = resume((name, [line("Helped build a UPI refund service in Go", "b1")]))
    assert build_plan(r, FACTS, None, "experienced", today=TODAY).sections == []


def test_free_text_section_names_are_never_printed():
    r = resume(
        ("Google Certified Expert, Ex-Microsoft", [line("Helped build refunds", "b1")]),
        ("Open Source & R/D", [line("Maintains a GST invoice checker", "b1")]),
        ("Open Source Contributions", [line("Maintains a GST invoice checker", "b1")]),
        ("Hobbies", [line("Chess", "b1")]),
    )
    plan = build_plan(r, FACTS, None, "experienced", today=TODAY)
    headings = [s.heading for s in plan.sections]
    assert headings == ["Additional Information", "Open Source", "Interests"]
    # Both unknown names share the one neutral heading.
    assert plan.sections[0].lines == ["Helped build refunds", "Maintains a GST invoice checker"]


def test_fact_without_visibility_key_is_refused():
    no_vis = {k: v for k, v in BULLET.items() if k != "visibility"}
    r = resume(("Experience", [line("x", "b1", "r2")]))
    with pytest.raises(UnverifiedFactError):
        build_plan(r, {**FACTS, "b1": no_vis}, None, "experienced", today=TODAY)
