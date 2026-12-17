"""Contact block extraction by code, and redaction before any AI call."""

from __future__ import annotations

import pytest

from app.importers.contact import extract_contact, prepare_for_ai
from app.importers.documents import docx_text, pdf_text
from app.importers.private import find_private, redact_biodata
from tests.importers.conftest import cdir, ground_truth


def _pdf(slug: str) -> str:
    return pdf_text((cdir(slug) / "inputs" / "old_resume.pdf").read_bytes())


@pytest.mark.parametrize(
    "slug,fields",
    [
        ("dev4y_rahul", ("name", "email", "phone", "city", "linkedin", "github")),
        ("fresher_ananya", ("name", "email", "phone", "city", "linkedin", "github")),
        ("gcc_manager_meera", ("name", "email", "phone", "city", "linkedin")),
    ],
)
def test_pdf_contact_block_is_found(slug, fields):
    expected = ground_truth(slug)["contact"]
    contact = extract_contact(_pdf(slug)).contact
    got = {
        "name": contact.name,
        "email": contact.email,
        "phone": contact.phone,
        "city": contact.city,
        "linkedin": next((x for x in contact.links if "linkedin" in x), None),
        "github": next((x for x in contact.links if "github" in x), None),
    }
    for field in fields:
        assert got[field] == expected[field], field


def test_docx_contact_block_is_found():
    text, _ = docx_text((cdir("dev4y_rahul") / "inputs" / "old_resume.docx").read_bytes())
    contact = extract_contact(text).contact
    expected = ground_truth("dev4y_rahul")["contact"]
    assert (contact.name, contact.email, contact.phone) == (
        expected["name"],
        expected["email"],
        expected["phone"],
    )


def test_photo_placeholder_and_fathers_middle_name_are_not_part_of_the_name():
    # "[PHOTO]ANANYA SURESH KULKARNI": SURESH is the father's name (biodata), not her name.
    contact = extract_contact(_pdf("fresher_ananya")).contact
    assert contact.name == "Ananya Kulkarni"
    assert "[PHOTO]" not in contact.name and "Suresh" not in contact.name


def test_bare_ten_digit_phone_is_normalised():
    contact = extract_contact("Asha Rao\nMob: 9000000042 | asha@example.com").contact
    assert contact.phone == "+91 90000 00042"


@pytest.mark.parametrize("slug", ["dev4y_rahul", "fresher_ananya", "gcc_manager_meera"])
def test_redacted_text_contains_none_of_the_contact(slug):
    expected = ground_truth(slug)["contact"]
    prepared = prepare_for_ai(_pdf(slug))
    low = prepared.text.lower()
    digits = "".join(ch for ch in expected["phone"] if ch.isdigit())[-10:]
    for value in (
        expected["email"],
        expected["phone"],
        digits,
        expected["name"],
        expected["linkedin"].rsplit("/", 1)[-1],
        expected["github"].rsplit("/", 1)[-1],
    ):
        assert value.lower() not in low
    assert "[redacted]" in prepared.text


def test_city_is_kept_because_it_is_not_a_way_to_reach_the_candidate():
    prepared = prepare_for_ai(_pdf("gcc_manager_meera"))
    assert "Hyderabad" in prepared.text  # employer location and snapshot cell stay


def test_biodata_values_are_redacted_including_wrapped_address():
    text = (
        "Present Address : Flat No. 402, Ilavanji Enclave, Lane 7,\n"
        "Poovarasu Nagar, Hyderabad - 500084, Telangana\n"
        "Date of Birth : 14-08-1991 Gender : Female\n"
        "Marital Status : Married Nationality : Indian\n"
        "Languages Known : English, Tamil\n"
    )
    out, kinds = redact_biodata(text)
    for value in ("Ilavanji", "500084", "14-08-1991", "Female", "Married", "Indian"):
        assert value not in out
    assert "Languages Known : English, Tamil" in out
    assert {"full_address", "date_of_birth", "gender", "marital_status", "nationality"} <= set(
        kinds
    )


def test_private_section_lines_are_found():
    text = (
        "notes\nworked on payments\n\n=== private (for forms only) ===\nnotice period 2 months\n"
        "current ctc 9.5 LPA\nexpected 1,400,000\n"
    )
    answers, idx = find_private(text)
    assert answers["notice_period_days"] == 60
    assert answers["current_ctc_lpa"] == 9.5
    assert answers["expected_ctc_lpa"] == 14
    assert 1 not in idx and {3, 4, 5, 6} <= idx


@pytest.mark.parametrize(
    "text,private",
    [
        ("Integrated Kafka for event driven salary disbursement notifications.", False),
        ("Integrated Visa and Mastercard tokenisation in the checkout API.", False),
        ("Built the employee relocation workflow in the HR portal.", False),
        ("current CTC - 14 LPA", True),
        ("notice period 90 days, no buyout option", True),
        ("open to relocate, Bengaluru or Hyderabad preferred", True),
        ("indian citizen, no visa needed for india roles.", True),
        ("Expected salary: 20 lakh", True),
    ],
)
def test_private_topic_is_about_the_candidates_own_terms(text, private):
    from app.importers.private import is_private_fact

    assert is_private_fact({"text": text, "source_quote": text}) is private


# --------------------------------------------------------------------------- adversarial headers


@pytest.mark.parametrize(
    "header",
    [
        "Kavya Iyer | Backend Developer",
        "KAVYA IYER - Software Engineer",
        "Kavya Iyer, Pune",
        "Name: Kavya Iyer",
        "Ms. Kavya Iyer",
        "RESUME\nKavya Iyer",
    ],
)
def test_name_is_found_in_common_header_layouts(header):
    text = f"{header}\nkavya.iyer@example.com | +91 90000 00077\nBuilt payment APIs in Java\n"
    prepared = prepare_for_ai(text)
    assert prepared.contact.name == "Kavya Iyer"
    assert prepared.name_known
    assert "kavya" not in prepared.text.lower() and "iyer" not in prepared.text.lower()
    assert "Built payment APIs in Java" in prepared.text


@pytest.mark.parametrize(
    "text",
    [
        "Backend Developer | Java\nkavya@example.com\nBuilt payment APIs in Java\n",
        "kavya@example.com | +91 90000 00077\nBuilt Payment APIs In Java\nLed Platform Team\n",
        "CURRICULUM VITAE\nPHOTO\nkavya@example.com\nWorked At Kestrel Payments\n",
    ],
)
def test_no_name_is_guessed_from_the_body(text):
    prepared = prepare_for_ai(text)
    assert prepared.contact.name is None
    assert not prepared.name_known
    assert "Java" in prepared.text or "Kestrel" in prepared.text or "Platform" in prepared.text


def test_social_handles_and_obfuscated_emails_are_redacted():
    text = (
        "Asha Rao\nTwitter: @asha_codes | Instagram - asha.builds\n"
        "mail: asha [at] example [dot] com\nLeetCode: solved 500 problems\n"
    )
    prepared = prepare_for_ai(text)
    low = prepared.text.lower()
    for value in ("asha_codes", "asha.builds", "example", "asha"):
        assert value not in low
    assert "solved 500 problems" in prepared.text  # not a handle
    assert prepared.contact.email == "asha@example.com"


# --------------------------------------------------------------------------- private answers


@pytest.mark.parametrize(
    "line,key,value",
    [
        ("currently drawing 18 lakhs, looking for 25 lakhs", "current_ctc_lpa", 18),
        ("currently drawing 18 lakhs, looking for 25 lakhs", "expected_ctc_lpa", 25),
        ("getting 12 L p.a. right now", "current_ctc_lpa", 12),
        ("can join in 45 days", "notice_period_days", 45),
        ("immediate joiner", "notice_period_days", 0),
    ],
)
def test_more_salary_and_joining_phrasings_are_private(line, key, value):
    answers, idx = find_private(f"worked on payments\n{line}\n")
    assert answers[key] == value
    assert idx == {1}


@pytest.mark.parametrize(
    "text,private",
    [
        ("currently drawing 18 lakhs", True),
        ("package of 9 LPA", True),
        ("available from 1st March", True),
        ("can join in 45 days", True),
        ("processed 5 lakh transactions per day", False),
        ("looking for 3 backend roles", False),
        ("joined the payments team in 2021", False),
    ],
)
def test_private_topic_covers_new_phrasings(text, private):
    from app.importers.private import is_private_fact

    assert is_private_fact({"text": text, "source_quote": text}) is private


def test_age_parents_occupation_hometown_and_wrapped_address_are_redacted():
    text = (
        "Asha Rao\nasha@example.com\n"
        "Age: 24     Father's Occupation: Farmer\n"
        "Hometown: Nashik\n"
        "Address: 12, Shivaji Lane\n"
        "Near Bus Stand, Pune 411001\n"
        "Maharashtra\n"
        "EXPERIENCE\nBuilt a payments API in Go.\n"
    )
    prepared = prepare_for_ai(text)
    for value in ("24", "Farmer", "Nashik", "Shivaji", "Bus Stand", "411001", "Maharashtra"):
        assert value not in prepared.text
    assert "Built a payments API in Go." in prepared.text
    assert {"age", "parent_occupation", "hometown", "full_address"} <= set(prepared.biodata)


def test_inline_biodata_in_notes_is_redacted():
    prepared = prepare_for_ai(
        "worked on payments\nage 24, unmarried\n", with_name=False, known=None
    )
    assert "24" not in prepared.text and "unmarried" not in prepared.text
    assert "worked on payments" in prepared.text


def _bomb_docx(pad_bytes: int) -> bytes:
    import io
    import zipfile

    src = (cdir("dev4y_rahul") / "inputs" / "old_resume.docx").read_bytes()
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(src)) as zin,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("word/media/pad.bin", b"\0" * pad_bytes)
    return out.getvalue()


def test_docx_decompression_bomb_is_rejected():
    from app.importers.base import ImportFailed

    data = _bomb_docx(30 * 1024 * 1024)
    assert len(data) < 1024 * 1024  # small upload, huge inflation
    with pytest.raises(ImportFailed, match="expands"):
        docx_text(data)
