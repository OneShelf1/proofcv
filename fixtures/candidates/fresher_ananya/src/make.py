"""Generate the binary inputs for the fictional candidate fresher_ananya.

Run from the candidate directory:
    uv run --python 3.12 --with reportlab --with python-docx --with pypdf python src/make.py

Outputs (deterministic, byte-identical on re-run):
    inputs/old_resume.pdf        from src/resume.md (2 pages, dated fresher layout)
    inputs/linkedin_export.zip   from src/linkedin/*.csv
This candidate has no DOCX.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

HERE = Path(__file__).resolve().parent
CAND = HERE.parent
INPUTS = CAND / "inputs"

PAGE_W, PAGE_H = A4
LEFT = 50
RIGHT = PAGE_W - 45
TOP = PAGE_H - 50
BOTTOM = 55

BODY_FONT = "Times-Roman"
BOLD_FONT = "Times-Bold"
BODY_SIZE = 11.5
LEADING = 16

# Old-style education table: fixed columns (x positions), small font.
TABLE_COLS = [LEFT, 160, 358, 440, 498]
TABLE_SIZE = 9.5

KV_VALUE_X = 200
ZIP_DATE = (2025, 8, 1, 9, 30, 0)
LINKEDIN_FILES = ["Positions.csv", "Education.csv", "Skills.csv", "Projects.csv", "Certifications.csv"]


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = w if not cur else f"{cur} {w}"
        if stringWidth(trial, font, size) <= width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class Writer:
    def __init__(self, path: Path) -> None:
        self.c = Canvas(str(path), pagesize=A4, invariant=1, pageCompression=0)
        self.c.setTitle("Resume")
        self.c.setAuthor("Ananya")
        self.c.setCreator("Microsoft Word 2013")
        self.c.setProducer("Microsoft Word 2013")
        self.c.setSubject("")
        self.c.setKeywords("")
        # invariant=1 pins creation/mod dates and the document ID, so output is byte-identical.
        self.y = TOP

    def need(self, h: float) -> None:
        if self.y - h < BOTTOM:
            self.page()

    def page(self) -> None:
        self.c.showPage()
        self.y = TOP

    def text(self, x: float, s: str, font: str = BODY_FONT, size: float = BODY_SIZE) -> None:
        self.c.setFont(font, size)
        self.c.drawString(x, self.y, s)

    def title(self, s: str) -> None:
        size = 20
        w = stringWidth(s, BOLD_FONT, size)
        x = (PAGE_W - w) / 2
        self.text(x, s, BOLD_FONT, size)
        self.c.setLineWidth(1)
        self.c.line(x, self.y - 3, x + w, self.y - 3)
        self.y -= 34

    def photo(self, s: str) -> None:
        bw, bh = 78, 92
        bx, by = RIGHT - bw, PAGE_H - 40 - bh
        self.c.setLineWidth(0.8)
        self.c.rect(bx, by, bw, bh)
        self.c.setFont(BODY_FONT, 10)
        self.c.drawCentredString(bx + bw / 2, by + bh / 2 - 3, s)

    def center(self, s: str, font: str = BODY_FONT, size: float = BODY_SIZE) -> None:
        self.need(LEADING)
        self.c.setFont(font, size)
        self.c.drawCentredString(PAGE_W / 2 - 30, self.y, s)
        self.y -= LEADING

    def heading(self, s: str) -> None:
        self.need(LEADING * 3)
        self.y -= 6
        self.c.setFillColor(HexColor("#D9D9D9"))
        self.c.rect(LEFT - 3, self.y - 4, RIGHT - LEFT + 6, 17, stroke=0, fill=1)
        self.c.setFillColor(black)
        self.text(LEFT, s, BOLD_FONT, 12.5)
        w = stringWidth(s, BOLD_FONT, 12.5)
        self.c.setLineWidth(0.8)
        self.c.line(LEFT, self.y - 2, LEFT + w, self.y - 2)
        self.y -= LEADING + 6

    def row(self, cells: list[str], bold: bool) -> None:
        font = BOLD_FONT if bold else BODY_FONT
        self.need(LEADING)
        for i, (x, cell) in enumerate(zip(TABLE_COLS, cells)):
            limit = (TABLE_COLS[i + 1] if i + 1 < len(TABLE_COLS) else RIGHT) - x - 4
            if stringWidth(cell, font, TABLE_SIZE) > limit:
                raise SystemExit(f"table cell too wide: {cell!r}")
            self.text(x, cell, font, TABLE_SIZE)
        self.c.setLineWidth(0.4)
        self.c.line(LEFT - 3, self.y - 5, RIGHT + 3, self.y - 5)
        self.y -= LEADING

    def kv(self, key: str, value: str) -> None:
        lines = wrap(value, BODY_FONT, BODY_SIZE, RIGHT - KV_VALUE_X - 10)
        self.need(LEADING * len(lines))
        self.text(LEFT, key)
        self.text(KV_VALUE_X, ":")
        for ln in lines:
            self.text(KV_VALUE_X + 10, ln)
            self.y -= LEADING

    def para(self, s: str, font: str = BODY_FONT, x: float = LEFT) -> None:
        for ln in wrap(s, font, BODY_SIZE, RIGHT - x):
            self.need(LEADING)
            self.text(x, ln, font)
            self.y -= LEADING

    def bullet(self, s: str) -> None:
        lines = wrap(s, BODY_FONT, BODY_SIZE, RIGHT - LEFT - 22)
        self.need(LEADING)
        self.text(LEFT + 8, "•")
        for ln in lines:
            self.need(LEADING)
            self.text(LEFT + 22, ln)
            self.y -= LEADING

    def sign(self, left: str, right: str) -> None:
        self.need(LEADING)
        self.text(LEFT, left)
        self.c.setFont(BODY_FONT, BODY_SIZE)
        self.c.drawRightString(RIGHT, self.y, right)
        self.y -= LEADING

    def save(self) -> None:
        self.c.showPage()
        self.c.save()


def build_pdf(src: Path, out: Path) -> None:
    raw = src.read_text(encoding="utf-8")
    if raw.startswith("<!--"):
        raw = raw[raw.index("-->") + 3 :]
    w = Writer(out)
    for line in raw.strip("\n").splitlines():
        line = line.rstrip()
        if not line:
            w.y -= 7
        elif line.startswith("!title "):
            w.title(line[7:])
        elif line.startswith("!photo "):
            w.photo(line[7:])
        elif line.startswith("!name "):
            w.center(line[6:], BOLD_FONT, 16)
            w.y -= 4
        elif line.startswith("!center "):
            w.center(line[8:])
        elif line.startswith("## "):
            w.heading(line[3:])
        elif line.startswith("!rowh "):
            w.row([c.strip() for c in line[6:].split("|")], bold=True)
        elif line.startswith("!row "):
            w.row([c.strip() for c in line[5:].split("|")], bold=False)
        elif line.startswith("!kv "):
            key, _, value = line[4:].partition(" : ")
            w.kv(key.strip(), value.strip())
        elif line.startswith("!bold "):
            w.para(line[6:], BOLD_FONT)
        elif line.startswith("!sign "):
            left, _, right = line[6:].partition(" || ")
            w.sign(left.strip(), right.strip())
        elif line == "!pagebreak":
            w.page()
        elif line.startswith("- "):
            w.bullet(line[2:])
        else:
            w.para(line)
    w.save()


def build_zip(src_dir: Path, out: Path) -> None:
    with zipfile.ZipFile(out, "w") as zf:
        for name in LINKEDIN_FILES:
            data = (src_dir / name).read_bytes()
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            zf.writestr(info, data)


def main() -> None:
    INPUTS.mkdir(parents=True, exist_ok=True)
    build_pdf(HERE / "resume.md", INPUTS / "old_resume.pdf")
    build_zip(HERE / "linkedin", INPUTS / "linkedin_export.zip")
    print("wrote", INPUTS / "old_resume.pdf")
    print("wrote", INPUTS / "linkedin_export.zip")


if __name__ == "__main__":
    main()
