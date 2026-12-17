"""Generate the binary inputs for the fictional candidate dev4y_rahul, then self-check.

Run from the candidate dir (fixtures/candidates/dev4y_rahul):

    uv run --python 3.12 --with reportlab --with python-docx --with pypdf python src/make.py

Outputs (deterministic: fixed metadata and zip timestamps, so re-running gives identical bytes):
    inputs/old_resume.docx      from src/resume_2023.md  (2023 resume, python-docx)
    inputs/old_resume.pdf       from src/resume_2025.md  (2025 1-page resume, reportlab)
    inputs/linkedin_export.zip  from src/linkedin/*.csv

After generating, every source_quote in expected/ground_truth.json is checked against the
extracted text of its source file. Exit code 1 if anything fails.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
INPUTS = ROOT / "inputs"
EXPECTED = ROOT / "expected" / "ground_truth.json"

# 2025-09-15 16:42:00 UTC: when the 2025 resume PDF was "exported".
PDF_EPOCH = int(dt.datetime(2025, 9, 15, 16, 42, 0, tzinfo=dt.timezone.utc).timestamp())

LINKEDIN_FILES = ["Positions.csv", "Education.csv", "Skills.csv", "Projects.csv", "Certifications.csv"]


# --------------------------------------------------------------------------- markup

def parse_markup(path: Path) -> list[tuple[str, str, str]]:
    """Tiny markup: '# ' title, '## ' section, '- ' bullet, 'a || b' row with right text, '' gap."""
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if not line:
            out.append(("gap", "", ""))
        elif line.startswith("## "):
            out.append(("section", line[3:], ""))
        elif line.startswith("# "):
            out.append(("title", line[2:], ""))
        elif line.startswith("- "):
            out.append(("bullet", line[2:], ""))
        elif " || " in line:
            left, right = line.split(" || ", 1)
            out.append(("row", left, right))
        else:
            out.append(("para", line, ""))
    return out


# --------------------------------------------------------------------------- zip helper

def write_deterministic_zip(dest: Path, members: list[tuple[str, bytes]], when: tuple) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            info = zipfile.ZipInfo(name, date_time=when)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            zf.writestr(info, data)
    dest.write_bytes(buf.getvalue())


# --------------------------------------------------------------------------- DOCX (2023)

def make_docx() -> Path:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.shared import Pt, Inches

    items = parse_markup(SRC / "resume_2023.md")
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(11)

    first_section_seen = False
    for kind, text, right in items:
        if kind == "gap":
            continue
        if kind == "title":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(text)
            r.bold = True
            r.underline = True
            r.font.size = Pt(16)
        elif kind == "section":
            p = doc.add_paragraph()
            r = p.add_run(text)
            r.bold = True
            if not first_section_seen:  # candidate name: big, left aligned (old Word template look)
                r.font.size = Pt(14)
                first_section_seen = True
            else:
                r.underline = True
                p.paragraph_format.space_before = Pt(8)
        elif kind == "bullet":
            doc.add_paragraph(text, style="List Bullet")
        elif kind == "row":
            p = doc.add_paragraph()
            p.paragraph_format.tab_stops.add_tab_stop(Inches(6.0), WD_TAB_ALIGNMENT.RIGHT)
            r = p.add_run(text)
            r.bold = True
            p.add_run("\t" + right)
        else:
            p = doc.add_paragraph()
            if text == "[PHOTO]":
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            p.add_run(text)

    cp = doc.core_properties
    cp.author = "Rahul"
    cp.last_modified_by = "Rahul"
    cp.title = "Resume"
    cp.revision = 7
    cp.created = dt.datetime(2023, 3, 10, 21, 14, 0)
    cp.modified = dt.datetime(2023, 3, 12, 22, 40, 0)
    cp.last_printed = dt.datetime(2023, 3, 12, 22, 41, 0)

    buf = io.BytesIO()
    doc.save(buf)
    # Re-pack with fixed timestamps so the bytes are reproducible.
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
        members = [(n, zf.read(n)) for n in zf.namelist()]
    dest = INPUTS / "old_resume.docx"
    write_deterministic_zip(dest, members, (2023, 3, 12, 22, 40, 0))
    return dest


# --------------------------------------------------------------------------- PDF (2025)

def make_pdf() -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas

    items = parse_markup(SRC / "resume_2025.md")
    dest = INPUTS / "old_resume.pdf"
    # invariant=1 alone stamps CreationDate/ModDate as 2000-01-01. reportlab takes the stamp from
    # SOURCE_DATE_EPOCH when it is set, so pin it to a realistic 2025 time (still deterministic).
    os.environ["SOURCE_DATE_EPOCH"] = str(PDF_EPOCH)
    c = canvas.Canvas(str(dest), pagesize=A4, invariant=1, pageCompression=0)
    c.setTitle("Rahul_Resume_final_v3")
    c.setAuthor("rahul")
    c.setCreator("Writer")
    c.setProducer("fixture make.py (reportlab)")

    width, height = A4
    left = 46
    right_edge = width - 40
    y = height - 50
    section = ""
    title_lines = 0
    row_count = 0

    def wrap_draw(text, font, size, x, indent_extra=0, leading=None):
        nonlocal y
        leading = leading or size + 2.6
        lines = simpleSplit(text, font, size, right_edge - x - indent_extra)
        c.setFont(font, size)
        for i, ln in enumerate(lines):
            c.drawString(x + (indent_extra if i else 0), y, ln)
            y -= leading

    for kind, text, right in items:
        if kind == "gap":
            y -= 3
            continue
        if kind == "title":
            c.setFont("Times-Bold", 17)
            c.drawCentredString(width / 2, y, text)
            y -= 14
            title_lines = 1
            continue
        if kind == "para" and title_lines and not section:
            # header lines under the name: centred, shrinking fonts (dated look)
            font, size = ("Helvetica-Oblique", 9.5) if title_lines == 1 else ("Helvetica", 7.6)
            for ln in simpleSplit(text, font, size, right_edge - left):
                c.setFont(font, size)
                c.drawCentredString(width / 2, y, ln)
                y -= size + 3
            title_lines += 1
            continue
        if kind == "section":
            section = text
            y -= 5
            c.setFont("Courier-Bold", 10.5)
            c.drawString(left - 6, y, text)
            c.setLineWidth(0.6)
            c.line(left - 6, y - 2.5, right_edge, y - 2.5)
            y -= 14
            continue
        if kind == "row":
            row_count += 1
            c.setFont("Helvetica-Bold", 9.5)
            c.drawString(left, y, text)
            c.setFont("Times-Italic", 9.5)
            c.drawRightString(right_edge, y, right)
            y -= 12
            continue
        if kind == "bullet":
            # inconsistent bullets/indent between the two jobs (copy-pasted from different files).
            # '*' not U+2022: a Helvetica '•' extracts through pypdf as U+007F (DEL), an unplanned trap.
            if section == "EXPERIENCE" and row_count == 1:
                c.setFont("Helvetica", 9.2)
                c.drawString(left + 8, y, "*")
                wrap_draw(text, "Helvetica", 9.2, left + 18)
            else:
                c.setFont("Times-Roman", 10)
                c.drawString(left + 16, y, "-")
                wrap_draw(text, "Times-Roman", 10, left + 26)
            continue
        # plain paragraph
        if section == "EXPERIENCE":
            wrap_draw(text, "Helvetica-Oblique", 9.2, left)
        elif section == "OBJECTIVE":
            wrap_draw(text, "Times-Italic", 10, left + 4)
        else:
            wrap_draw(text, "Helvetica", 9.2, left)

    if y < 40:
        raise SystemExit(f"PDF overflowed the page (y={y:.1f}); it must stay 1 page")
    c.showPage()
    c.save()
    return dest


# --------------------------------------------------------------------------- LinkedIn ZIP

def make_linkedin_zip() -> Path:
    members = []
    for name in LINKEDIN_FILES:
        data = (SRC / "linkedin" / name).read_bytes().replace(b"\r\n", b"\n")
        members.append((name, data))
    dest = INPUTS / "linkedin_export.zip"
    write_deterministic_zip(dest, members, (2025, 11, 20, 6, 30, 0))
    return dest


# --------------------------------------------------------------------------- self-check

def collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    return "\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)


def docx_text(path: Path) -> str:
    from docx import Document

    return "\n".join(p.text for p in Document(str(path)).paragraphs)


def csv_cells(zip_path: Path, member: str) -> list[str]:
    with zipfile.ZipFile(zip_path) as zf:
        text = zf.read(member).decode("utf-8")
    return [cell for row in csv.reader(io.StringIO(text)) for cell in row]


def quote_found(source_file: str, quote: str, cache: dict) -> bool:
    if source_file not in cache:
        if source_file.endswith(".pdf"):
            cache[source_file] = ("text", collapse(pdf_text(ROOT / source_file)))
        elif source_file.endswith(".docx"):
            cache[source_file] = ("text", docx_text(ROOT / source_file))
        elif ".zip/" in source_file:
            zp, member = source_file.split(".zip/", 1)
            cache[source_file] = ("cells", csv_cells(ROOT / (zp + ".zip"), member))
        else:
            cache[source_file] = ("text", (ROOT / source_file).read_text(encoding="utf-8"))
    kind, payload = cache[source_file]
    if kind == "cells":
        return any(quote in cell for cell in payload)
    if source_file.endswith(".pdf"):
        return collapse(quote) in payload
    return quote in payload


def self_check() -> int:
    from pypdf import PdfReader

    errors = []
    pages = len(PdfReader(str(INPUTS / "old_resume.pdf")).pages)
    if pages != 1:
        errors.append(f"old_resume.pdf has {pages} pages, expected 1")

    if not EXPECTED.exists():
        print("no expected/ground_truth.json yet; skipped quote check")
        return 1 if errors else 0

    gt = json.loads(EXPECTED.read_text(encoding="utf-8"))
    ids = [f["id"] for f in gt["facts"]]
    if len(ids) != len(set(ids)):
        errors.append("duplicate fact ids")
    idset = set(ids)
    for fid in ids:
        if not fid.startswith(gt["candidate"] + "-f"):
            errors.append(f"bad id {fid}")
    for ref in gt["vague_bullets"]:
        if ref not in idset:
            errors.append(f"vague_bullets refers to unknown {ref}")
    if len(gt["vague_bullets"]) < 5:
        errors.append("need at least 5 vague_bullets")
    for group in ("conflicts", "duplicates"):
        for item in gt[group]:
            for ref in item["fact_ids"]:
                if ref not in idset:
                    errors.append(f"{group} refers to unknown {ref}")

    cache: dict = {}
    for f in gt["facts"]:
        sf = f["source_file"]
        base = sf.split(".zip/")[0] + ".zip" if ".zip/" in sf else sf
        if not (ROOT / base).exists():
            errors.append(f"{f['id']}: missing source {sf}")
            continue
        if not quote_found(sf, f["source_quote"], cache):
            errors.append(f"{f['id']}: quote not found in {sf}: {f['source_quote']!r}")

    for e in errors:
        print("FAIL", e)
    print(f"checked {len(gt['facts'])} facts: {'OK' if not errors else str(len(errors)) + ' errors'}")
    return 1 if errors else 0


def main() -> int:
    INPUTS.mkdir(exist_ok=True)
    for p in (make_docx(), make_pdf(), make_linkedin_zip()):
        print("wrote", p.relative_to(ROOT))
    return self_check()


if __name__ == "__main__":
    sys.exit(main())
