"""LinkedIn export import: code only, scored against every candidate's answer key."""

from __future__ import annotations

import csv
import io
import zipfile

import pytest

from app.importers import ImportFailed, import_linkedin_zip, parse_evidence
from app.importers.scoring import score_source
from app.importers.text import number_in
from tests.importers.conftest import CANDIDATES, cdir, ground_truth


def _zip_bytes(slug: str) -> bytes:
    return (cdir(slug) / "inputs" / "linkedin_export.zip").read_bytes()


def _cells(slug: str) -> list[str]:
    out = []
    with zipfile.ZipFile(cdir(slug) / "inputs" / "linkedin_export.zip") as zf:
        for name in zf.namelist():
            rows = list(csv.reader(io.StringIO(zf.read(name).decode("utf-8-sig"), newline="")))
            out += [c for row in rows[1:] for c in row]
    return out


@pytest.mark.parametrize("slug", CANDIDATES)
def test_every_linkedin_fact_in_ground_truth_is_found_and_none_invented(slug):
    gt = ground_truth(slug)
    result = import_linkedin_zip(_zip_bytes(slug))
    score = score_source("linkedin", result.facts, gt["facts"], result.source_text)
    assert score.expected > 0
    assert score.missed == [], f"missed {score.missed}"
    assert score.invented == [], f"invented {[f['text'] for f in score.invented]}"
    assert score.bad_quote == [] and score.bad_metric == []


@pytest.mark.parametrize("slug", CANDIDATES)
def test_linkedin_quotes_are_exact_cells_or_sentences_of_cells(slug):
    cells = _cells(slug)
    result = import_linkedin_zip(_zip_bytes(slug))
    for fact in result.facts:
        assert any(fact["source_quote"] in cell for cell in cells), fact["source_quote"]
        for m in fact["metrics"]:
            assert number_in(m["value"], fact["source_quote"])


@pytest.mark.parametrize("slug", CANDIDATES)
def test_linkedin_facts_shape_and_status(slug):
    result = import_linkedin_zip(_zip_bytes(slug))
    assert result.kind == "linkedin"
    assert result.contact is None
    keys = {
        "id",
        "type",
        "text",
        "organization",
        "title",
        "start_date",
        "end_date",
        "metrics",
        "skills",
        "source_quote",
        "confidence",
        "status",
        "visibility",
        "evidence",
    }
    ids = set()
    for fact in result.facts:
        assert set(fact) == keys
        assert fact["status"] == "unverified"
        assert fact["visibility"] == "resume"
        assert fact["type"] != "link"
        ev = parse_evidence(fact["evidence"])
        assert ev and ev[0]["source"] == "linkedin_export"
        assert fact["id"] not in ids
        ids.add(fact["id"])


def test_rahul_positions_roles_bullets_and_dates():
    result = import_linkedin_zip(_zip_bytes("dev4y_rahul"))
    roles = [f for f in result.facts if f["type"] == "role"]
    assert [(r["title"], r["organization"], r["start_date"], r["end_date"]) for r in roles] == [
        ("Backend Engineer", "Rupeeline Technologies Pvt Ltd", "2023-10", None),
        ("Software Engineer", "Nilgiri Infotech Solutions Pvt Ltd", "2022-07", "2023-09"),
        ("Associate Engineer", "Nilgiri Infotech Solutions Pvt Ltd", "2021-07", "2022-06"),
    ]
    bullets = [
        f for f in result.facts if f["type"] == "bullet" and f["title"] == "Backend Engineer"
    ]
    assert [b["source_quote"] for b in bullets] == [
        "Building payment and payout systems at a fintech startup.",
        "Java, Spring Boot, Kafka, PostgreSQL.",
    ]
    # Skills are only those named in the sentence, spelled as written there.
    assert bullets[1]["skills"] == ["Java", "Spring Boot", "Kafka", "PostgreSQL"]


def test_year_only_education_dates_stay_null_and_grade_is_a_metric():
    result = import_linkedin_zip(_zip_bytes("dev4y_rahul"))
    edu = [f for f in result.facts if f["type"] == "education"]
    assert all(f["start_date"] is None and f["end_date"] is None for f in edu)
    grade = next(f for f in edu if f["source_quote"] == "CGPA 7.6")
    assert grade["metrics"] == [{"value": 7.6, "unit": "CGPA"}]


def test_kubernetes_is_imported_only_as_the_listed_skill():
    # The skill is in Skills.csv, so it is imported (unverified); nothing adds a level to it.
    result = import_linkedin_zip(_zip_bytes("dev4y_rahul"))
    k8s = [f for f in result.facts if "kubernetes" in f["text"].lower()]
    assert [f["text"] for f in k8s] == ["Kubernetes"]
    assert k8s[0]["status"] == "unverified"


def test_ananya_award_and_metrics_from_project_description():
    result = import_linkedin_zip(_zip_bytes("fresher_ananya"))
    award = next(f for f in result.facts if f["type"] == "award")
    assert award["source_quote"] == "Finalist at Deccan CodeSprint 2024 (top 8 out of 150 teams)."
    assert award["metrics"] == [
        {"value": 8, "unit": "rank (top N)"},
        {"value": 150, "unit": "teams"},
    ]
    cov = next(f for f in result.facts if "coverage" in f["text"])
    assert cov["metrics"] == [{"value": 45, "unit": "%"}, {"value": 70, "unit": "%"}]
    assert "2024" not in {str(m["value"]) for f in result.facts for m in f["metrics"]}


def test_meera_expired_certification_keeps_its_end_date():
    result = import_linkedin_zip(_zip_bytes("gcc_manager_meera"))
    cert = next(
        f
        for f in result.facts
        if f["title"] == "Certified Cloud Solutions Architect - Professional"
    )
    assert (cert["start_date"], cert["end_date"]) == ("2021-12", "2024-12")
    assert "Dec 2021 - Dec 2024" in cert["text"]


def test_source_text_has_no_profile_urls():
    result = import_linkedin_zip(_zip_bytes("fresher_ananya"))
    assert "ananyak-fixture" not in result.source_text
    assert "github.com" not in result.source_text


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_bom_nested_folder_missing_members_and_embedded_newlines():
    data = _make_zip(
        {
            "Basic_LinkedInDataExport/Positions.csv": "﻿Company Name,Title,Description,Location,"
            'Started On,Finished On\nAcme Widgets Pvt. Ltd.,Engineer,"- Built the billing API.\n'
            '- Cut p95 latency from 900ms to 300ms.",Pune,Jan 2020,Mar 2022\n',
        }
    )
    result = import_linkedin_zip(data)
    quotes = [f["source_quote"] for f in result.facts]
    assert quotes == ["Engineer", "Built the billing API.", "Cut p95 latency from 900ms to 300ms."]
    latency = result.facts[2]
    assert latency["metrics"] == [{"value": 900, "unit": "ms"}, {"value": 300, "unit": "ms"}]
    assert any("Skills.csv is not in the export" in w for w in result.warnings)


def test_bad_zip_and_empty_export_fail_cleanly():
    with pytest.raises(ImportFailed):
        import_linkedin_zip(b"not a zip")
    with pytest.raises(ImportFailed):
        import_linkedin_zip(_make_zip({"Connections.csv": "First Name\nX\n"}))


def test_private_and_biodata_cells_never_become_facts():
    data = _make_zip(
        {
            "Positions.csv": "Company Name,Title,Description,Location,Started On,Finished On\n"
            "Acme Widgets,Engineer,Built the billing API. Current CTC 12 LPA. "
            "Date of Birth: 01-01-2000.,"
            "Pune,Jan 2020,\n",
        }
    )
    result = import_linkedin_zip(data)
    texts = " ".join(f["text"] for f in result.facts)
    assert "CTC" not in texts and "Birth" not in texts
    assert result.private_answers["current_ctc_lpa"] == 12
