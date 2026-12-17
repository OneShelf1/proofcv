"""LinkedIn data-export ZIP importer. Code only: no AI sees this data.

Reads the candidate's own export (Positions, Education, Skills, Projects, Certifications CSVs).
Every fact quotes the exact text of one CSV cell. Description and activity cells are split into
sentences, one bullet fact each, so the candidate verifies each claim on its own.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile

from app.ai.redact import redact_contacts
from app.importers.base import FactChecker, ImportFailed, ImportResult
from app.importers.text import (
    extract_metrics,
    find_skills,
    parse_month_year,
    split_sentences,
)

MAX_ZIP_BYTES = 20 * 1024 * 1024
MAX_MEMBER_BYTES = 5 * 1024 * 1024

HEADERS = {
    "Positions.csv": [
        "Company Name",
        "Title",
        "Description",
        "Location",
        "Started On",
        "Finished On",
    ],
    "Education.csv": [
        "School Name",
        "Start Date",
        "End Date",
        "Notes",
        "Degree Name",
        "Activities",
    ],
    "Skills.csv": ["Name"],
    "Projects.csv": ["Title", "Description", "Url", "Started On", "Finished On"],
    "Certifications.csv": [
        "Name",
        "Url",
        "Authority",
        "Started On",
        "Finished On",
        "License Number",
    ],
}
AWARD_RE = re.compile(
    r"(?i)\b(?:finalist|winner|won|awarded|award|prize|runner[- ]?up|medal|scholarship|"
    r"top\s+\d+\s+(?:out\s+)?of)\b"
)


def _read_members(data: bytes) -> dict[str, list[dict[str, str]]]:
    if len(data) > MAX_ZIP_BYTES:
        raise ImportFailed("The LinkedIn export is too large (20 MB max).")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ImportFailed(
            "This is not a valid ZIP file. Upload the LinkedIn data export ZIP."
        ) from exc
    out: dict[str, list[dict[str, str]]] = {}
    with zf:
        by_name = {}
        for info in zf.infolist():
            base = info.filename.rsplit("/", 1)[-1]
            for wanted in HEADERS:
                if base.lower() == wanted.lower() and wanted not in by_name:
                    by_name[wanted] = info
        for wanted, info in by_name.items():
            if info.file_size > MAX_MEMBER_BYTES:
                raise ImportFailed(f"{wanted} in the export is too large.")
            try:
                raw = zf.read(info).decode("utf-8-sig")
            except (UnicodeDecodeError, zipfile.BadZipFile, RuntimeError) as exc:
                raise ImportFailed(f"{wanted} in the export cannot be read as UTF-8 text.") from exc
            reader = csv.DictReader(io.StringIO(raw, newline=""))
            rows = [{k: (v or "") for k, v in row.items() if isinstance(k, str)} for row in reader]
            out[wanted] = rows
    return out


def _render_source(members: dict[str, list[dict[str, str]]]) -> str:
    """Readable text of every cell, verbatim, one ``Column: value`` per line, per row."""
    parts = []
    for name in HEADERS:
        for i, row in enumerate(members.get(name, []), start=2):
            lines = [f"{name} row {i}"]
            lines += [f"{col}: {val}" for col, val in row.items() if val.strip()]
            parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _row_support(row: dict[str, str]) -> str:
    """Every cell of a CSV row, verbatim: what backs a fact's company, title and dates."""
    return "\n".join(f"{col}: {val}" for col, val in row.items() if val and val.strip())


def _range_text(start: str, end: str, *, ongoing_word: str | None) -> str:
    start, end = start.strip(), end.strip()
    if start and end:
        return f"{start} - {end}"
    if start and ongoing_word:
        return f"{start} - {ongoing_word}"
    return start or end


def _sentence_facts(
    cell: str,
    *,
    where: str,
    organization: str | None,
    title: str | None,
    start: str | None,
    end: str | None,
    vocab: list[str],
    support: str = "",
) -> list[dict]:
    out = []
    for sentence in split_sentences(cell):
        ftype = "award" if AWARD_RE.search(sentence) else "bullet"
        out.append(
            {
                "type": ftype,
                "text": sentence,
                "organization": organization,
                "title": title,
                "start_date": start,
                "end_date": end,
                "metrics": extract_metrics(sentence),
                "skills": find_skills(sentence, vocab),
                "source_quote": sentence,
                "confidence": 1.0,
                "_where": where,
                "_support": support,
            }
        )
    return out


def _positions(rows: list[dict[str, str]], vocab: list[str]) -> list[dict]:
    out = []
    for i, row in enumerate(rows, start=2):
        company = row.get("Company Name", "").strip()
        title = row.get("Title", "").strip()
        if not (company or title):
            continue
        start = parse_month_year(row.get("Started On"))
        end = parse_month_year(row.get("Finished On"))
        where = f"Positions.csv row {i}"
        span = _range_text(
            row.get("Started On", ""), row.get("Finished On", ""), ongoing_word="present"
        )
        location = row.get("Location", "").strip()
        bits = [f"{title} at {company}" if title and company else title or company]
        if location:
            bits.append(location)
        if span:
            bits.append(span)
        out.append(
            {
                "type": "role",
                "text": ", ".join(bits),
                "organization": company or None,
                "title": title or None,
                "start_date": start,
                "end_date": end,
                "metrics": [],
                "skills": [],
                "source_quote": title or company,
                "confidence": 1.0,
                "_where": f"{where}, {'Title' if title else 'Company Name'}",
                "_support": _row_support(row),
            }
        )
        out += _sentence_facts(
            row.get("Description", ""),
            where=f"{where}, Description",
            organization=company or None,
            title=title or None,
            start=start,
            end=end,
            vocab=vocab,
            support=_row_support(row),
        )
    return out


def _education(rows: list[dict[str, str]], vocab: list[str]) -> list[dict]:
    out = []
    for i, row in enumerate(rows, start=2):
        school = row.get("School Name", "").strip()
        degree = row.get("Degree Name", "").strip()
        if not (school or degree):
            continue
        where = f"Education.csv row {i}"
        years = _range_text(row.get("Start Date", ""), row.get("End Date", ""), ongoing_word=None)
        start = parse_month_year(row.get("Start Date"))
        end = parse_month_year(row.get("End Date"))
        text = ", ".join(b for b in (degree, school, years.replace(" - ", "-")) if b)
        out.append(
            {
                "type": "education",
                "text": text,
                "organization": school or None,
                "title": degree or None,
                "start_date": start,
                "end_date": end,
                "metrics": [],
                "skills": [],
                "source_quote": degree or school,
                "confidence": 1.0,
                "_where": f"{where}, {'Degree Name' if degree else 'School Name'}",
                "_support": _row_support(row),
            }
        )
        notes = row.get("Notes", "")
        if notes.strip():
            out.append(
                {
                    "type": "education",
                    "text": f"{notes.strip()} ({degree or school})",
                    "organization": school or None,
                    "title": degree or None,
                    "start_date": None,
                    "end_date": None,
                    "metrics": extract_metrics(notes),
                    "skills": [],
                    "source_quote": notes.strip(),
                    "confidence": 1.0,
                    "_where": f"{where}, Notes",
                    "_support": _row_support(row),
                }
            )
        out += _sentence_facts(
            row.get("Activities", ""),
            where=f"{where}, Activities",
            organization=school or None,
            title=None,
            start=None,
            end=None,
            vocab=vocab,
            support=_row_support(row),
        )
    return out


def _skills(rows: list[dict[str, str]]) -> list[dict]:
    out = []
    for i, row in enumerate(rows, start=2):
        name = row.get("Name", "").strip()
        if not name:
            continue
        out.append(
            {
                "type": "skill",
                "text": name,
                "organization": None,
                "title": None,
                "start_date": None,
                "end_date": None,
                "metrics": [],
                "skills": [name],
                "source_quote": name,
                "confidence": 1.0,
                "_where": f"Skills.csv row {i}",
            }
        )
    return out


def _projects(rows: list[dict[str, str]], vocab: list[str]) -> list[dict]:
    out = []
    for i, row in enumerate(rows, start=2):
        title = row.get("Title", "").strip()
        desc = row.get("Description", "").strip()
        if not (title or desc):
            continue
        where = f"Projects.csv row {i}"
        start = parse_month_year(row.get("Started On"))
        end = parse_month_year(row.get("Finished On"))
        sentences = split_sentences(desc)
        # A one-sentence description is the project's own proof; a longer one holds several
        # claims, each of which becomes a fact of its own under the project title.
        single = len(sentences) <= 1 and bool(desc)
        text = f"{title}: {desc}" if single and title else title or desc
        quote = desc if single or not title else title
        out.append(
            {
                "type": "project",
                "text": text,
                "organization": None,
                "title": title or None,
                "start_date": start,
                "end_date": end,
                "metrics": extract_metrics(desc) if single else [],
                "skills": find_skills(desc, vocab) if single else [],
                "source_quote": quote,
                "confidence": 1.0,
                "_where": f"{where}, {'Description' if quote == desc else 'Title'}",
                "_support": _row_support(row),
            }
        )
        if not single and title:
            out += _sentence_facts(
                desc,
                where=f"{where}, Description",
                organization=None,
                title=title or None,
                start=start,
                end=end,
                vocab=vocab,
                support=_row_support(row),
            )
    return out


def _certifications(rows: list[dict[str, str]], vocab: list[str]) -> list[dict]:
    out = []
    for i, row in enumerate(rows, start=2):
        name = row.get("Name", "").strip()
        if not name:
            continue
        authority = row.get("Authority", "").strip()
        issued = row.get("Started On", "").strip()
        expires = row.get("Finished On", "").strip()
        licence = row.get("License Number", "").strip()
        bits = [name]
        if authority:
            bits.append(authority)
        # "Finished On" is an expiry for some certificates and a course end for others: say
        # neither, just give the dates as written.
        if issued and expires:
            bits.append(f"{issued} - {expires}")
        elif issued:
            bits.append(f"issued {issued}")
        elif expires:
            bits.append(f"until {expires}")
        if licence:
            bits.append(f"licence {licence}")
        out.append(
            {
                "type": "certification",
                "text": ", ".join(bits),
                "organization": authority or None,
                "title": name,
                "start_date": parse_month_year(issued),
                "end_date": parse_month_year(expires),
                "metrics": [],
                "skills": find_skills(name, vocab),
                "source_quote": name,
                "confidence": 1.0,
                "_where": f"Certifications.csv row {i}, Name",
                "_support": _row_support(row),
            }
        )
    return out


def import_linkedin_zip(data: bytes) -> ImportResult:
    """Import the candidate's own LinkedIn data export ZIP. Pure function, no AI, no DB."""
    members = _read_members(data)
    warnings: list[str] = []
    missing = [name for name in HEADERS if name not in members]
    if len(missing) == len(HEADERS):
        raise ImportFailed(
            "No LinkedIn CSVs found. Upload the ZIP from LinkedIn's 'Get a copy of your data'."
        )
    for name in missing:
        warnings.append(f"{name} is not in the export; nothing imported from it.")
    for name, rows in members.items():
        cols = set(rows[0]) if rows else set()
        lacking = [c for c in HEADERS[name] if rows and c not in cols]
        if lacking:
            warnings.append(f"{name} has no column {', '.join(lacking)}; those cells were skipped.")

    vocab = [r.get("Name", "").strip() for r in members.get("Skills.csv", []) if r.get("Name")]
    proposals = (
        _positions(members.get("Positions.csv", []), vocab)
        + _education(members.get("Education.csv", []), vocab)
        + _skills(members.get("Skills.csv", []))
        + _projects(members.get("Projects.csv", []), vocab)
        + _certifications(members.get("Certifications.csv", []), vocab)
    )
    # Profile URLs (with the username) in Url cells are contact data: keep them out of storage.
    source_text = redact_contacts(_render_source(members), None)
    checker = FactChecker("linkedin", source_text)
    facts = checker.check_all(proposals, code=True)
    return ImportResult(
        kind="linkedin",
        label="LinkedIn data export",
        source_text=source_text,
        facts=facts,
        contact=None,
        private_answers=checker.private_answers or None,
        warnings=warnings + checker.warnings,
    )
