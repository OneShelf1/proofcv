"""Generate the binary inputs for the fictional candidate gcc_manager_meera, then self-check.

Run from the candidate dir (fixtures/candidates/gcc_manager_meera):

    uv run --python 3.12 --with reportlab --with python-docx --with pypdf python src/make.py

Outputs (deterministic: reportlab invariant mode, fixed metadata, fixed zip timestamps):
    inputs/old_resume.pdf       from src/resume.md  (March 2022 resume, 3 pages, reportlab)
    inputs/linkedin_export.zip  from src/linkedin/*.csv

No DOCX for this candidate. After generating, expected/ground_truth.json is rebuilt by
src/build_ground_truth.py, and every source_quote is checked against the extracted text of its source.
Exit code 1 if any quote is missing or the PDF is not 3 pages.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
INPUTS = ROOT / "inputs"
EXPECTED = ROOT / "expected" / "ground_truth.json"

LINKEDIN_FILES = ["Positions.csv", "Education.csv", "Skills.csv", "Projects.csv", "Certifications.csv"]
ZIP_TIME = (2026, 11, 30, 21, 14, 0)  # when the candidate requested her LinkedIn export

# --------------------------------------------------------------------------- PDF


def render_pdf(md_path: Path, out: Path) -> int:
    """Render the tiny markup of resume.md in a dated, two-column-by-spacing biodata style. Returns the page count.

    Markup: '::photo' photo box, '# ' centred title, '## ' shaded heading, '** ' bold line, '- ' bullet,
    'left || right' two columns faked with x offsets, '' gap. Pages break by themselves when the text runs
    out of room (like Word, with "keep with next" on headings); there are no forced page breaks, so the
    3-page length comes from the content and the roomy old-Word style (10pt, generous line spacing).
    Text in the photo band must fit left of the photo box, or rendering stops with an error.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    width, height = A4
    left, right_col, top, bottom = 48, 330, height - 50, 62
    size, lead, bold_lead, head_gap = 10, 17.5, 19, 23
    photo_w, photo_h = 80, 100
    photo_x, photo_y = width - 48 - photo_w, height - 40 - photo_h  # lower-left corner of the photo box
    lines = md_path.read_text(encoding="utf-8").splitlines()

    def run(total: int | None) -> int:
        c = canvas.Canvas(str(out), pagesize=A4, invariant=1, pageCompression=0)
        c.setTitle("Meera_Iyer_Resume_Mar2022")
        c.setAuthor("Meera")
        c.setCreator("Microsoft Word 2016")
        c.setProducer("Microsoft Word 2016")
        c.setSubject("")
        c.setKeywords("")
        page, y = 1, top

        def footer() -> None:
            c.setFont("Times-Italic", 8)
            c.drawCentredString(width / 2, 30, f"Page {page} of {total or '?'}")

        def new_page() -> None:
            nonlocal page, y
            footer()
            c.showPage()
            page += 1
            y = top

        def right_limit() -> float:
            # beside the photo box (on page 1) text and heading bars must stop short of it
            return photo_x - 10 if page == 1 and y > photo_y - 6 else width - left

        def draw(x: float, text: str, font: str) -> None:
            if x + c.stringWidth(text, font, size) > right_limit():
                raise SystemExit(f"line runs into the photo box or margin on page {page}: {text!r}")
            c.drawString(x, y, text)

        for i, raw in enumerate(lines):
            line = raw.rstrip()
            if line == "::photo":
                c.setLineWidth(0.8)
                c.rect(photo_x, photo_y, photo_w, photo_h)
                c.setFont("Helvetica", 8)
                c.drawCentredString(photo_x + photo_w / 2, photo_y + photo_h / 2 - 2, "PHOTO")
                continue
            if not line:
                y -= 8
                continue
            heading = line.startswith("## ")
            # keep with next: a heading never sits alone at the foot of a page
            if y < bottom or (heading and y - head_gap - lead < bottom):
                new_page()
            if line.startswith("# "):
                c.setFont("Times-Bold", 16)
                c.drawCentredString(width / 2 - 40, y, line[2:])
                c.setLineWidth(1)
                c.line(width / 2 - 125, y - 3, width / 2 + 45, y - 3)
                y -= 26
                continue
            if heading:
                c.setFillGray(0.85)
                c.rect(left - 4, y - 4, right_limit() - left + 8, 16, stroke=0, fill=1)
                c.setFillGray(0)
                c.setFont("Times-Bold", 12)
                # the heading text keeps its run of spaces: the "two columns" are faked with spacing
                c.drawString(left, y, line[3:])
                y -= head_gap
                continue
            bold = line.startswith("** ")
            if bold:
                line = line[3:]
            bullet = line.startswith("- ")
            if bullet:
                line = line[2:]
            font = "Helvetica-Bold" if bold else "Helvetica"
            c.setFont(font, size)
            x = left + 14 if bullet else left
            if bullet:
                c.drawString(left + 4, y, "\u2022")
            if " || " in line:
                a, b = line.split(" || ", 1)
                draw(x, a, font)
                # fake column: fixed x, pushed right when the left text is too long to fit
                rx = max(right_col if not bold else 420, x + c.stringWidth(a, font, size) + 24)
                draw(rx, b, font)
            else:
                draw(x, line, font)
            y -= bold_lead if bold else lead
        footer()
        c.save()
        return page

    pages = run(None)  # dry run to count pages for the "Page n of N" footer
    return run(pages)


# --------------------------------------------------------------------------- zip


def make_zip(out: Path) -> None:
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in LINKEDIN_FILES:
            data = (SRC / "linkedin" / name).read_bytes()
            info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            zf.writestr(info, data)


# --------------------------------------------------------------------------- self-check

WS = re.compile(r"\s+")


def collapse(s: str) -> str:
    return WS.sub(" ", s).strip()


def corpus_for(source_file: str) -> tuple[list[str], bool]:
    if source_file == "inputs/old_resume.pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(ROOT / source_file))
        return ["\n".join(p.extract_text() or "" for p in reader.pages)], True
    if source_file.startswith("inputs/linkedin_export.zip/"):
        member = source_file.split("/", 2)[2]
        with zipfile.ZipFile(ROOT / "inputs/linkedin_export.zip") as zf:
            raw = zf.read(member).decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(raw, newline="")))
        return [cell for row in rows[1:] for cell in row], False
    if source_file == "inputs/braindump.txt":
        return [(ROOT / source_file).read_text(encoding="utf-8")], True
    if source_file.startswith("inputs/github/"):
        return [(ROOT / source_file).read_text(encoding="utf-8")], True
    raise ValueError(f"unknown source_file {source_file}")


def self_check() -> int:
    from pypdf import PdfReader

    problems = []
    pages = len(PdfReader(str(INPUTS / "old_resume.pdf")).pages)
    if pages != 3:
        problems.append(f"old_resume.pdf has {pages} pages, expected 3")
    if not EXPECTED.is_file():
        print("no expected/ground_truth.json yet; skipped quote check")
        return 1 if problems else 0
    gt = json.loads(EXPECTED.read_text(encoding="utf-8"))
    cache: dict[str, tuple[list[str], bool]] = {}
    for fact in gt["facts"]:
        sf = fact["source_file"]
        if sf not in cache:
            texts, coll = corpus_for(sf)
            cache[sf] = ([collapse(t) for t in texts] if coll else texts, coll)
        texts, coll = cache[sf]
        q = collapse(fact["source_quote"]) if coll else fact["source_quote"]
        if not any(q in t for t in texts):
            problems.append(f"{fact['id']}: quote not found in {sf}: {fact['source_quote']!r}")
    for p in problems:
        print("FAIL", p)
    print(f"self-check: {len(gt['facts'])} facts, {pages} PDF pages, {len(problems)} problems")
    return 1 if problems else 0


def main() -> int:
    INPUTS.mkdir(exist_ok=True)
    pages = render_pdf(SRC / "resume.md", INPUTS / "old_resume.pdf")
    print(f"old_resume.pdf: {pages} pages")
    make_zip(INPUTS / "linkedin_export.zip")
    sys.path.insert(0, str(SRC))
    import build_ground_truth  # the answer key is generated, not hand-edited

    print(f"ground_truth.json: {build_ground_truth.write(EXPECTED)} facts")
    return self_check()


if __name__ == "__main__":
    sys.exit(main())
