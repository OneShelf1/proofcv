import re
from urllib.parse import urlsplit

import pytest

from app.ai.redact import (
    REDACTED,
    ContactDataLeak,
    assert_no_contact_data,
    find_contact_data,
    redact_contacts,
    redact_value,
)
from app.domain import ContactInfo
from tests.ai.conftest import CANDIDATES, fixture_contact


def _phone_forms(phone: str) -> list[str]:
    digits = re.sub(r"\D", "", phone)
    national = digits[-10:]
    a, b = national[:5], national[5:]
    return [
        phone,
        f"+91{national}",
        f"+91-{a}-{b}",
        f"(+91) {a} {b}",
        f"0091 {a} {b}",
        f"0{a} {b}",
        f"{a}-{b}",
        f"{a} {b}",
        national,
        f"{national[:3]} {national[3:6]} {national[6:]}",
        f"tel:+91{national}",
    ]


def _link_forms(link: str) -> list[str]:
    parts = urlsplit(link)
    host = parts.hostname.removeprefix("www.")
    path = parts.path.rstrip("/")
    handle = path.strip("/").split("/")[-1]
    return [
        link,
        link.rstrip("/") + "/",
        f"http://{host}{path}",
        f"{host}{path}",
        f"www.{host}{path}",
        f"{host.upper()}{path}",
        f"https://{host}{path}/some-repo",
        f"@{handle}",
        handle,
    ]


def _name_forms(name: str) -> list[str]:
    first, *rest = name.split()
    last = rest[-1]
    return [
        name,
        name.upper(),
        name.lower(),
        f"{last} {first}",
        f"{last.upper()}, {first}",
        first.lower(),
        f"{first[0]}. {last}",
    ]


def _email_forms(email: str) -> list[str]:
    local = email.split("@")[0]
    return [email, email.upper(), f"mailto:{email}", f"<{email}>", local]


def _all_forms(contact: ContactInfo) -> list[tuple[str, str]]:
    forms = [("phone", f) for f in _phone_forms(contact.phone)]
    forms += [("email", f) for f in _email_forms(contact.email)]
    forms += [("name", f) for f in _name_forms(contact.name)]
    for link in contact.links:
        forms += [("link", f) for f in _link_forms(link)]
    return forms


def _leaks(text: str, contact: ContactInfo) -> list[str]:
    """Contact values still visible in ``text``, checked independently of the redactor."""
    lowered = text.lower()
    found = []
    for part in contact.name.split():
        if len(part) >= 3 and re.search(rf"(?<![a-z]){re.escape(part.lower())}(?![a-z])", lowered):
            found.append("name")
    if contact.email.lower() in lowered or contact.email.split("@")[0].lower() in lowered:
        found.append("email")
    national = re.sub(r"\D", "", contact.phone)[-10:]
    if national in re.sub(r"\D", "", text):
        found.append("phone")
    for link in contact.links:
        handle = urlsplit(link).path.strip("/").split("/")[-1].lower()
        if handle in lowered:
            found.append("link")
    return found


@pytest.mark.parametrize("slug", CANDIDATES)
def test_every_contact_form_is_redacted(slug):
    contact = fixture_contact(slug)
    for kind, form in _all_forms(contact):
        text = f"Notes: reach me at {form} for details. Worked on payments for 3 years."
        redacted = redact_contacts(text, contact)
        assert REDACTED in redacted, (kind, form)
        assert _leaks(redacted, contact) == [], (kind, form, redacted)
        assert find_contact_data(redacted, contact) == [], (kind, form, redacted)
        assert "for 3 years" in redacted  # the rest of the sentence survives


@pytest.mark.parametrize("slug", CANDIDATES)
def test_resume_header_is_fully_redacted(slug):
    contact = fixture_contact(slug)
    header = (
        f"{contact.name.upper()}\n{contact.city} | {contact.phone} | {contact.email} | "
        + " | ".join(contact.links)
    )
    redacted = redact_contacts(header, contact)
    assert _leaks(redacted, contact) == []
    assert contact.city in redacted  # the city is location, not a contact detail
    assert_no_contact_data(redacted, contact)


@pytest.mark.parametrize(
    "text",
    [
        "Mail priya.test@example.org about it",
        "Call +91 01234 56789 after 6",
        "Call 90000 00099 after 6",
        "Office 020-26123456 ext",
        "US line +1 (415) 555-0100",
        "London +44 20 7946 0958",
        "see https://example.com/portfolio/me",
        "see www.example.in/about",
        "profile linkedin.com/in/someone-else",
        "code at github.com/someone-else/repo",
        "site someone.github.io/projects",
        "app someone-demo.vercel.app",
        # formats the first version missed
        "Call 98765.43210 after 6",
        "Call 98765/43210 after 6",
        "Call +91.98765.43210 after 6",
        "Mail rahul.menon[at]example[dot]com today",
        "Mail rahul.menon (at) example (dot) com today",
        "Mail rahul.menon {at} example.com today",
        "Mail rahul.menon at example dot com today",
        "Mail rahul.menon @ example.com today",
        "Portfolio: ravikumar.dev",
        "Website - ravi.in",
        "Blog: ravi.hashnode.dev/posts",
        "see ravi.in/projects for more",
        "see ravikumar.dev/blog/first for more",
        "LinkedIn - in/ravi-kumar-123",
        "LinkedIn: in/ravi",
        "Pin: 560034",
        "PIN code 411 001",
        "Bengaluru - 560034",
        "Hyderabad, 500081",
        "Address: 12, 4th Cross, HSR Layout",
        "Flat No. 12, Lake View Apartments, Kondapur",
    ],
)
def test_patterns_catch_contact_data_without_a_contact_record(text):
    redacted = redact_contacts(text, None)
    assert REDACTED in redacted
    assert find_contact_data(redacted, None) == []
    with pytest.raises(ContactDataLeak):
        assert_no_contact_data(text, None)


@pytest.mark.parametrize(
    "text",
    [
        "Helped build a UPI refund service in Go that cut refund time from 48 hours to 6 hours",
        "Matches about 20,000 refunds a day; 99.9% uptime; p95 latency 120 ms",
        "B.E. Computer Engineering, 2018-2022, CGPA 8.1, 82.4%",
        "Python 3.12, Node.js, ASP.NET, Next.js, C++ 17, .NET 8",
        "Team of 4 engineers across 2 time zones, Jul 2022 - Present",
        "Ranked 1234 in CodeChef Starters 98; solved 450+ problems",
        "Reduced AWS bill by INR 3.5 lakh per month",
        "Application id 2024-INT-00042 submitted 2024-05-01",
        "B.Tech/M.Tech in CSE; B.E./B.Sc accepted",
        "Implemented address-space isolation for the sandbox",
        "Worked on-site at Infosys for 2 years",
        "Socket.io/redis for chat; Web: ASP.NET/C# and React",
        "Shipped versions 1,2,3 of the SDK; 1,00,000 users",
        "Ranked 4 of 120 teams; scored 98.5 percentile",
        "Deployed on Hyderabad region (ap-south-2) in 2023",
        "Kafka at scale: 3 brokers, 12 partitions",
    ],
)
def test_ordinary_resume_text_is_untouched(text):
    assert redact_contacts(text, None) == text
    assert find_contact_data(text, None) == []


def test_assert_no_contact_data_names_kinds_never_values():
    contact = fixture_contact(CANDIDATES[0])
    text = f"{contact.name} {contact.email} {contact.phone} {contact.links[0]}"
    with pytest.raises(ContactDataLeak) as caught:
        assert_no_contact_data(text, contact)
    message = str(caught.value)
    assert {"name", "email", "phone"} <= set(caught.value.kinds)
    assert _leaks(message, contact) == []
    assert contact.email not in message


def test_assert_no_contact_data_passes_clean_text():
    contact = fixture_contact(CANDIDATES[0])
    assert_no_contact_data("Wrote the reconciliation job in Java", contact)
    assert_no_contact_data("", contact)


def test_redact_value_walks_nested_json():
    contact = fixture_contact(CANDIDATES[0])
    value = {
        "facts": [
            {
                "text": f"Built by {contact.name}",
                "metrics": [{"value": 48, "unit": "hours"}],
                "evidence": {"quote": f"see {contact.links[-1]}"},
            },
        ],
        "n": 3,
    }
    out = redact_value(value, contact)
    assert out["facts"][0]["text"] == f"Built by {REDACTED}"
    assert out["facts"][0]["evidence"]["quote"] == f"see {REDACTED}"
    assert out["facts"][0]["metrics"] == [{"value": 48, "unit": "hours"}]
    assert out["n"] == 3


def test_redaction_keeps_json_valid():
    import json

    contact = fixture_contact(CANDIDATES[0])
    doc = json.dumps({"q": f"{contact.links[0]}", "e": contact.email, "p": contact.phone})
    redacted = redact_contacts(doc, contact)
    assert json.loads(redacted) == {"q": REDACTED, "e": REDACTED, "p": REDACTED}


# --- names joined by separators or nothing -------------------------------------------------


@pytest.mark.parametrize(
    "form",
    [
        "Rahul_Menon_Resume.pdf",
        "rahul_menon",
        "rahulmenon",
        "RahulMenon",
        "Rahul.Menon",
        "RAHUL-MENON",
        "menon_rahul",
        "Menon, Rahul",
        "rahul__menon",
    ],
)
def test_joined_full_name_is_redacted_and_guarded(form):
    contact = fixture_contact("dev4y_rahul")
    text = f"File: {form} (2 pages)"
    redacted = redact_contacts(text, contact)
    assert "rahul" not in redacted.lower() and "menon" not in redacted.lower(), redacted
    assert "(2 pages)" in redacted
    assert_no_contact_data(redacted, contact)
    with pytest.raises(ContactDataLeak):
        assert_no_contact_data(text, contact)


def test_guard_is_independent_of_the_redaction_detectors(monkeypatch):
    """Even if every redaction detector missed, the normalised known-value check still fires."""
    import app.ai.redact as redact_module

    monkeypatch.setattr(redact_module, "find_contact_data", lambda text, contact: [])
    contact = fixture_contact("dev4y_rahul")
    national = re.sub(r"\D", "", contact.phone)[-10:]
    spaced_phone = " . ".join([national[:5], national[5:]])
    for text, kind in [
        ("rahul___menon wrote this", "name"),
        ("RAHUL//MENON", "name"),
        (contact.email.upper(), "email"),
        (f"call {spaced_phone}", "phone"),
        ("see LinkedIn.com/in/rahulmenon-fixture", "link"),
        ("handle rahulmenon_fixture", "link_username"),
    ]:
        with pytest.raises(ContactDataLeak) as caught:
            assert_no_contact_data(text, contact)
        assert kind in caught.value.kinds, (text, caught.value.kinds)
    assert_no_contact_data("Wrote the reconciliation job in Java", contact)


def test_fixture_fact_ids_survive_redaction():
    contact = fixture_contact("dev4y_rahul")
    text = '{"id": "dev4y_rahul-f01", "text": "Rahul built it"}'
    expected = '{"id": "dev4y_rahul-f01", "text": "[redacted] built it"}'
    assert redact_contacts(text, contact) == expected
    assert_no_contact_data(redact_contacts(text, contact), contact)


# --- ordinary words that share a name part -------------------------------------------------


@pytest.mark.parametrize(
    "contact",
    [
        ContactInfo(name="Dev Ram Ray", email="hello@devram.in"),
        ContactInfo(name="Sai Dev", email="info@saidev.in"),
        ContactInfo(name="Ram Sai", email="contact@ramsai.in"),
    ],
)
@pytest.mark.parametrize(
    "text",
    [
        "Led the Dev team; upgraded 16 GB RAM servers; ray tracing project",
        "Moved the DevOps pipeline to GitHub Actions; RAM usage down",
        "Said hello to the info desk; contact the team",
        "Ray tracing demo for the dev conference",
    ],
)
def test_name_parts_that_are_common_words_are_left_alone(contact, text):
    assert redact_contacts(text, contact) == text
    assert_no_contact_data(text, contact)


def test_full_name_made_of_common_words_is_still_redacted():
    contact = ContactInfo(name="Dev Ram Ray", email="hello@devram.in", phone="+91 90000 00077")
    for form in [
        "Dev Ram Ray",
        "DEV RAM RAY",
        "devramray",
        "Dev_Ram",
        "Ray, Dev",
        "hello@devram.in",
    ]:
        redacted = redact_contacts(f"By {form} today", contact)
        assert redacted == f"By {REDACTED} today", (form, redacted)


def test_single_name_parts_are_redacted_in_name_like_forms():
    contact = fixture_contact("dev4y_rahul")
    text = "Rahul wrote it; RAHUL reviewed; rahul_dev merged; Menon approved"
    redacted = redact_contacts(text, contact)
    assert redacted == (
        f"{REDACTED} wrote it; {REDACTED} reviewed; {REDACTED}_dev merged; {REDACTED} approved"
    )
