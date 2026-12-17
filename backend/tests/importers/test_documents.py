"""PDF / DOCX / brain-dump import with a fake AI provider.

The fake returns the answer key's facts for that source plus planted bad proposals: an invented
quote, a metric that is not in its quote, a number in the text that is not in its quote, a CTC
fact, a biodata fact, a link fact and a fact holding an email. Code must keep the good ones and
drop or reroute every bad one. No real AI provider is called.
"""

from __future__ import annotations

import pytest

from app.ai.redact import assert_no_contact_data
from app.domain import ContactInfo
from app.importers import (
    NO_AI_WARNING,
    ImportFailed,
    import_braindump,
    import_resume_docx,
    import_resume_pdf,
    parse_evidence,
)
from app.importers.documents import NO_NAME_NOTES_WARNING, NO_NAME_WARNING
from app.importers.resume_parser import CODE_PARSER_WARNING
from app.importers.scoring import score_source
from app.importers.text import collapse
from tests.importers.conftest import (
    SOURCE_FILES,
    FakeProvider,
    as_extracted,
    cdir,
    contact_values,
    ground_truth,
    gt_facts,
    known_contact,
)

CASES = [
    ("dev4y_rahul", "pdf"),
    ("dev4y_rahul", "docx"),
    ("dev4y_rahul", "braindump"),
    ("fresher_ananya", "pdf"),
    ("fresher_ananya", "braindump"),
    ("gcc_manager_meera", "pdf"),
    ("gcc_manager_meera", "braindump"),
]
# Answer-key facts that code drops on purpose, because the text claims more than the source:
# - fresher_ananya-f74 says "2 interns"; the quote says "me and 1 more intern".
# - dev4y_rahul-f02, -f10, -f128 state the year 2023 ("as of March 2023"), which the DOCX text
#   never states (the answer key knows the resume's date from outside the text).
# - gcc_manager_meera-f136 gives the title "Certified Cloud Solutions Architect - Professional"
#   for a quote that only says "NCA-CSA": the full title is not in the source.
DROPPED_ON_PURPOSE = {
    "fresher_ananya-f74",
    "dev4y_rahul-f02",
    "dev4y_rahul-f10",
    "dev4y_rahul-f128",
    "gcc_manager_meera-f136",
}

BIODATA_VALUES = {
    "dev4y_rahul": ["14-03-1999", "Suresh Menon", "682030", "Lakshmi Residency"],
    "fresher_ananya": ["14/03/2004", "Suresh Ramchandra", "411000", "Sahyadri Vihar", "SURESH"],
    "gcc_manager_meera": ["14-08-1991", "500084", "600020", "Ilavanji Enclave", "Kurinji Cross"],
}


def run_import(slug: str, kind: str, provider, contact=None):
    """Import one fixture source. Brain dumps get the stored contact, as the API passes it."""
    path = cdir(slug) / SOURCE_FILES[kind]
    if kind == "braindump" and contact is None:
        contact = known_contact(slug)
    if kind == "pdf":
        return import_resume_pdf(path.read_bytes(), provider, contact=contact)
    if kind == "docx":
        return import_resume_docx(path.read_bytes(), provider, contact=contact)
    return import_braindump(path.read_text(encoding="utf-8"), provider, contact=contact)


def planted(good: list[dict]) -> list[dict]:
    bullet = next(f for f in good if f["type"] == "bullet")
    base = {
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": [],
        "confidence": 0.9,
    }
    return [
        # 1. a quote that is not in the source
        {
            **base,
            "type": "bullet",
            "text": "Led the platform rewrite for 40 banks",
            "source_quote": "Led the platform rewrite for 40 banks",
        },
        # 2. a metric whose value is not in the quote
        {**bullet, "metrics": [{"value": 987, "unit": "%"}]},
        # 3. a number in the text that the quote does not state
        {**bullet, "text": bullet["text"] + " across 987 services"},
        # 4. a salary fact: rerouted to private answers
        {
            **base,
            "type": "bullet",
            "text": "Current CTC is 31 LPA",
            "source_quote": "current CTC 31 LPA",
        },
        # 5. biodata: dropped
        {
            **base,
            "type": "bullet",
            "text": "Date of birth 01-01-1990",
            "source_quote": "Date of Birth",
        },
        # 6. a link: not a fact type (links are contact data)
        {**base, "type": "link", "text": "github profile", "source_quote": bullet["source_quote"]},
        # 7. a fact carrying an email
        {**bullet, "text": "Contact: someone@example.com"},
    ]


@pytest.mark.parametrize("slug,kind", CASES)
def test_good_facts_kept_and_planted_ones_dropped(slug, kind):
    gt = ground_truth(slug)
    good = [as_extracted(f) for f in gt_facts(slug, SOURCE_FILES[kind]) if f["type"] != "link"]
    provider = FakeProvider(good + planted(good))
    result = run_import(slug, kind, provider)

    score = score_source(kind, result.facts, gt["facts"], result.source_text)
    assert score.invented == [], [f["text"] for f in score.invented]
    assert score.bad_quote == [] and score.bad_metric == []
    dropped = {f["id"] for f in gt_facts(slug, SOURCE_FILES[kind])} & DROPPED_ON_PURPOSE
    assert set(score.missed) == dropped, score.missed
    assert len(result.facts) == len(good) - len(dropped)

    texts = [f["text"] for f in result.facts]
    assert "Led the platform rewrite for 40 banks" not in texts
    assert all("987" not in t for t in texts)
    assert all(m["value"] != 987 for f in result.facts for m in f["metrics"])
    assert all("CTC" not in t and "LPA" not in t for t in texts)
    assert all("birth" not in t.lower() for t in texts)
    assert all("@" not in t for t in texts)
    assert result.private_answers is not None
    assert any("quote is not in the source" in w for w in result.warnings)
    assert any("number is not in its quote" in w for w in result.warnings)
    assert any("private form answers" in w for w in result.warnings)
    assert any("biodata" in w for w in result.warnings)


@pytest.mark.parametrize("slug,kind", CASES)
def test_facts_are_unverified_with_evidence(slug, kind):
    good = [as_extracted(f) for f in gt_facts(slug, SOURCE_FILES[kind]) if f["type"] != "link"]
    result = run_import(slug, kind, FakeProvider(good))
    source = {"pdf": "resume_pdf", "docx": "resume_docx", "braindump": "brain_dump"}[kind]
    for fact in result.facts:
        assert fact["status"] == "unverified"
        assert fact["visibility"] == "resume"
        ev = parse_evidence(fact["evidence"])
        assert ev[0]["source"] == source
        assert ev[0]["quote"] == collapse(fact["source_quote"])


@pytest.mark.parametrize("slug,kind", CASES)
def test_ai_receives_text_only_without_contact_or_biodata(slug, kind):
    provider = FakeProvider([])
    result = run_import(slug, kind, provider)
    assert len(provider.calls) == 1
    sent, sent_kind = provider.calls[0]
    assert sent_kind == kind
    assert isinstance(sent, str) and not sent.startswith("%PDF") and not sent.startswith("PK")
    assert sent == result.source_text  # what is stored is exactly what the AI saw
    lowered = sent.lower()
    for value in contact_values(slug):
        assert value.lower() not in lowered, f"contact value leaked ({kind})"
    for value in BIODATA_VALUES[slug]:
        assert value.lower() not in lowered, f"biodata leaked ({kind})"
    assert_no_contact_data(sent, known_contact(slug))


@pytest.mark.parametrize("slug", ["dev4y_rahul", "fresher_ananya", "gcc_manager_meera"])
def test_private_answers_from_braindump_match_ground_truth(slug):
    expected = ground_truth(slug)["private_answers"]
    provider = FakeProvider([])
    result = run_import(slug, "braindump", provider)
    got = result.private_answers
    for key in ("notice_period_days", "current_ctc_lpa", "expected_ctc_lpa", "relocation"):
        assert got[key] == expected[key], key
    assert got["preferred_cities"] == expected["preferred_cities"]
    assert "citizen" in got["work_authorization"].lower()
    # The private lines are never sent to the AI or stored in the source text.
    sent = provider.calls[0][0].lower()
    assert "lpa" not in sent and "notice period" not in sent
    assert "[private]" in sent


def test_braindump_with_known_contact_redacts_the_self_introduction():
    provider = FakeProvider([])
    run_import("dev4y_rahul", "braindump", provider, contact=known_contact("dev4y_rahul"))
    assert "rahul" not in provider.calls[0][0].lower()


@pytest.mark.parametrize("slug", ["dev4y_rahul", "fresher_ananya", "gcc_manager_meera"])
def test_braindump_without_a_stored_name_is_not_sent_to_the_ai(slug):
    # A name used later in the notes ("kavya built the API") cannot be found by pattern, so
    # notes go to the AI only once the stored name is known.
    provider = FakeProvider([as_extracted(f) for f in gt_facts(slug, SOURCE_FILES["braindump"])])
    text = (cdir(slug) / SOURCE_FILES["braindump"]).read_text(encoding="utf-8")
    result = import_braindump(text, provider)
    assert provider.calls == []
    assert result.facts == []
    assert NO_NAME_NOTES_WARNING in result.warnings
    assert result.source_text.strip()  # still saved, with what code could remove
    assert result.private_answers  # private answers are read by code without the AI
    first = ground_truth(slug)["contact"]["name"].split()[0].lower()
    assert first not in result.source_text.lower().split("\n", 3)[0]


@pytest.mark.parametrize(
    "opener",
    [
        "Hello! I am Kavya Iyer, backend dev",
        "kavya here. 3 yrs exp",
        "hi, kavya here",
        "my name is kavya iyer",
        "kavya - notes for my resume",
    ],
)
def test_braindump_openers_never_reach_the_ai(opener):
    text = f"{opener}\nbuilt the payments API in java\nkavya built the webhook consumer too\n"
    provider = FakeProvider([])
    result = import_braindump(text, provider, contact=ContactInfo(name="Kavya Iyer"))
    sent = provider.calls[0][0].lower()
    assert "kavya" not in sent and "iyer" not in sent
    assert "built the payments api in java" in sent
    # Without the stored contact the opener is still removed from what is saved.
    result = import_braindump(text, FakeProvider([]))
    assert "kavya" not in result.source_text.lower().splitlines()[0]


def test_braindump_opener_word_that_is_not_a_name_is_kept():
    text = "payments - what i did\nworked on payments and the payments API\n"
    provider = FakeProvider([])
    import_braindump(text, provider, contact=ContactInfo(name="Kavya Iyer"))
    assert provider.calls[0][0].count("payments") == 3


@pytest.mark.parametrize(
    "header",
    [
        "Kavya Iyer | Backend Developer",
        "KAVYA IYER - Software Engineer",
        "Kavya Iyer, Pune",
        "Name: Kavya Iyer",
        "Kavya Iyer",
    ],
)
def test_resume_header_formats_keep_the_name_from_the_ai(header):
    text = (
        f"{header}\nkavya.iyer@example.com | +91 90000 00077\nEXPERIENCE\n"
        "Built payment APIs in Java for Kavya's team.\n"
    )
    good = {
        "type": "bullet",
        "text": "Built payment APIs in Java",
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": ["Java"],
        "source_quote": "Built payment APIs in Java",
        "confidence": 0.9,
    }
    provider = FakeProvider([good])
    result = import_resume_docx(_docx(text), provider)
    sent = provider.calls[0][0]
    assert "kavya" not in sent.lower() and "iyer" not in sent.lower()
    assert "Built payment APIs in Java" in sent  # body words are not mistaken for the name
    assert result.contact.name == "Kavya Iyer"
    assert [f["text"] for f in result.facts] == ["Built payment APIs in Java"]


def test_resume_without_a_findable_name_is_not_sent_to_the_ai():
    text = (
        "Backend Developer | Java\nkavya.iyer@example.com | +91 90000 00077\n"
        "Built payment APIs in Java.\nKavya Iyer led the platform team.\n"
    )
    provider = FakeProvider([])
    result = import_resume_docx(_docx(text), provider)
    assert provider.calls == []
    assert NO_NAME_WARNING in result.warnings
    assert result.contact.name is None
    # The name-like parts of the email are removed from the saved text.
    assert "kavya" not in result.source_text.lower() and "iyer" not in result.source_text.lower()
    # With the stored contact the import goes ahead.
    provider = FakeProvider([])
    import_resume_docx(_docx(text), provider, contact=ContactInfo(name="Kavya Iyer"))
    assert provider.calls and "kavya" not in provider.calls[0][0].lower()


def _docx(text: str) -> bytes:
    import io

    import docx

    doc = docx.Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- planted lies

RESUME = """Asha Rao
asha.rao@example.com | +91 90000 00099
EXPERIENCE
Kestrel Payments Pvt Ltd, Pune    Jul 2021 - Present
Software Engineer
- Built payment status APIs in Java and Spring Boot.
- Served 10 users in the pilot of the merchant dashboard.
- Part of a team of 4 engineers on the payouts service.
- Reduced API latency by 30 ms for the status endpoint.
- Working on payments since 2021.
EDUCATION
B.E. Computer Engineering, Deccan College of Engineering, 2017-2021, CGPA 7.6
CERTIFICATIONS
Oracle Certified Java Programmer
LANGUAGES
English, Hindi
"""


def _bullet(text, quote, **extra):
    base = {
        "type": "bullet",
        "text": text,
        "organization": None,
        "title": None,
        "start_date": None,
        "end_date": None,
        "metrics": [],
        "skills": [],
        "source_quote": quote,
        "confidence": 0.9,
    }
    base.update(extra)
    return base


PLANTED_LIES = {
    "skill fact with an unrelated quote": _bullet("Kubernetes", "Java", type="skill"),
    "certification with an unrelated quote": _bullet(
        "AWS Certified Solutions Architect Professional",
        "Built payment status APIs in Java",
        type="certification",
        title="AWS Certified Solutions Architect Professional",
    ),
    "inflated role title and other employer": _bullet(
        "Senior Engineering Manager at Google",
        "Software Engineer",
        type="role",
        title="Senior Engineering Manager",
        organization="Google",
        start_date="2015-01",
    ),
    "award with an unrelated quote": _bullet(
        "Won the Smart India Hackathon", "Built payment status APIs in Java", type="award"
    ),
    "language with an unrelated quote": _bullet("Tamil", "English, Hindi", type="language"),
    "one-letter quote": _bullet("Built payment status APIs", "a"),
    "scale word: 10k for 10": _bullet(
        "Served 10k users in the pilot", "Served 10 users in the pilot"
    ),
    "scale word in the metric unit": _bullet(
        "Served users in the pilot",
        "Served 10 users in the pilot",
        metrics=[{"value": 10, "unit": "thousand users"}],
    ),
    "number word: ten for 4": _bullet(
        "Led a team of ten engineers on payouts", "team of 4 engineers on the payouts service"
    ),
    "unit swap: % for ms": _bullet(
        "Reduced API latency by 30%",
        "Reduced API latency by 30 ms",
        metrics=[{"value": 30, "unit": "%"}],
    ),
    "year not in the source": _bullet(
        "Working on payments since 2015", "Working on payments since 2021"
    ),
    "inflated grade": _bullet(
        "B.E. Computer Engineering, CGPA 9.6",
        "B.E. Computer Engineering, Deccan College of Engineering, 2017-2021, CGPA 7.6",
        type="education",
        title="B.E. Computer Engineering",
        organization="Deccan College of Engineering",
        metrics=[{"value": 7.6, "unit": "CGPA"}],
    ),
}


@pytest.mark.parametrize("name", list(PLANTED_LIES))
def test_planted_lie_is_dropped(name):
    provider = FakeProvider([PLANTED_LIES[name]])
    result = import_resume_docx(_docx(RESUME), provider)
    assert result.facts == [], (name, result.facts)
    assert any(w.startswith("Dropped a proposed fact") for w in result.warnings)


def test_skills_the_quote_does_not_name_are_removed():
    padded = _bullet(
        "Built payment status APIs in Java and Spring Boot",
        "Built payment status APIs in Java and Spring Boot.",
        skills=["Java", "Spring Boot", "Kubernetes", "Kafka"],
    )
    result = import_resume_docx(_docx(RESUME), FakeProvider([padded]))
    assert [f["skills"] for f in result.facts] == [["Java", "Spring Boot"]]
    assert sum("Removed the skill" in w for w in result.warnings) == 2


def test_role_dates_and_employer_must_be_in_the_source_next_to_the_quote():
    role = _bullet(
        "Software Engineer at Kestrel Payments",
        "Software Engineer",
        type="role",
        title="Software Engineer",
        organization="Kestrel Payments Pvt Ltd",
        start_date="2021-07",
        end_date="2023-01",
    )
    wrong_org = dict(role, organization="Infosys", text="Software Engineer")
    result = import_resume_docx(_docx(RESUME), FakeProvider([role, wrong_org]))
    kept, cleared = result.facts
    assert (kept["organization"], kept["start_date"], kept["end_date"]) == (
        "Kestrel Payments Pvt Ltd",
        "2021-07",
        None,  # "Present", not Jan 2023
    )
    assert cleared["organization"] is None
    assert any("Cleared the organisation" in w for w in result.warnings)


def test_ai_cannot_claim_code_only_backing():
    # "_support" is for code importers; from the AI it is stripped before the checks.
    lie = _bullet(
        "Served 10k users in the pilot",
        "Served 10 users in the pilot",
        _support="10k users",
        _where="anything",
    )
    result = import_resume_docx(_docx(RESUME), FakeProvider([lie]))
    assert result.facts == []


def test_social_handles_are_redacted_and_facts_holding_them_dropped():
    text = RESUME.replace("EXPERIENCE", "Twitter: @asha_codes | LeetCode: asha_lc\nEXPERIENCE")
    fact = _bullet("Posts as asha_codes", "Twitter: @asha_codes")
    provider = FakeProvider([fact])
    result = import_resume_docx(_docx(text), provider)
    assert "asha_codes" not in provider.calls[0][0] and "asha_lc" not in provider.calls[0][0]
    assert result.facts == []
    assert "https://x.com/asha_codes" in result.contact.links


def test_contact_leak_becomes_import_failed(monkeypatch):
    from app.ai.redact import ContactDataLeak
    from app.importers import documents

    def leak(*args, **kwargs):
        raise ContactDataLeak(["email"])

    monkeypatch.setattr(documents, "prepare_for_ai", leak)
    with pytest.raises(ImportFailed, match="not sent to the AI"):
        import_resume_docx(_docx(RESUME), FakeProvider([]))


def test_pdf_errors_inside_pypdf_become_import_failed(monkeypatch):
    import pypdf

    class Broken:
        def __init__(self, *args, **kwargs):
            raise NotImplementedError("unsupported encryption")

    monkeypatch.setattr(pypdf, "PdfReader", Broken)
    with pytest.raises(ImportFailed):
        import_resume_pdf(b"%PDF-1.7", FakeProvider([]))

    class BadPage:
        is_encrypted = False

        @property
        def pages(self):
            raise IndexError("malformed page tree")

    monkeypatch.setattr(pypdf, "PdfReader", lambda *a, **k: BadPage())
    with pytest.raises(ImportFailed):
        import_resume_pdf(b"%PDF-1.7", FakeProvider([]))


@pytest.mark.parametrize("slug,kind", CASES)
def test_ai_unavailable_keeps_text_and_returns_code_drafts(slug, kind):
    result = run_import(slug, kind, FakeProvider(unavailable=True))
    assert result.facts  # the code-only parser's word-for-word drafts
    assert all(f["status"] == "unverified" and f["confidence"] <= 0.5 for f in result.facts)
    assert CODE_PARSER_WARNING in result.warnings
    assert "add facts by form" in NO_AI_WARNING
    assert result.source_text.strip()
    if kind != "braindump":
        assert (
            result.contact is not None
            and result.contact.email == ground_truth(slug)["contact"]["email"]
        )


def test_none_provider_from_ai_layer_if_present():
    ai = pytest.importorskip("app.ai")
    get_provider = getattr(ai, "get_provider", None)
    if get_provider is None:
        pytest.skip("app.ai.get_provider not built yet")
    from app.config import Settings

    provider = get_provider(Settings(ai_provider="none"))
    result = run_import("dev4y_rahul", "pdf", provider)
    assert result.facts and CODE_PARSER_WARNING in result.warnings


def test_corrupt_files_raise_import_failed():
    with pytest.raises(ImportFailed):
        import_resume_pdf(b"%PDF-1.4 garbage", FakeProvider([]))
    with pytest.raises(ImportFailed):
        import_resume_docx(b"not a docx", FakeProvider([]))


def test_docx_tables_are_reported_not_read():
    import io

    import docx

    doc = docx.Document()
    doc.add_paragraph("Asha Rao")
    doc.add_paragraph("Built a payments API in Go.")
    table = doc.add_table(rows=1, cols=1)
    table.rows[0].cells[0].text = "Hidden table claim"
    buf = io.BytesIO()
    doc.save(buf)
    provider = FakeProvider([])
    result = import_resume_docx(buf.getvalue(), provider)
    assert "Hidden table claim" not in provider.calls[0][0]
    assert any("table cell" in w for w in result.warnings)
    assert "asha" not in provider.calls[0][0].lower()
