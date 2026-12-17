"""Code-only resume and brain-dump parser: draft facts copied word for word, no AI.

Used when the AI is not available (``AI_PROVIDER=none``) or its output is invalid. It reads the
already-cleaned source text (contact data, biodata and private answers removed by
:func:`app.importers.contact.prepare_for_ai`) and proposes facts that the normal
:class:`app.importers.base.FactChecker` checks with ``code=True``.

Rules (they keep the parser from inventing anything):

- Every fact's ``text`` is the exact source wording of one line, bullet or list item
  (whitespace-normalised, a leading bullet glyph or list number removed); ``source_quote`` is
  the same span. Nothing is paraphrased, merged into a new sentence or inferred.
- Sections are found by the standard Indian-resume headings. Personal details (except nothing),
  declaration, objective, hobbies and the header block above the first heading are skipped.
- A skill is a fact only when it is written in a skills section, split on commas, pipes and
  semicolons. Skills are never guessed from bullets.
- Dates are filled only when a month and year are written (``Jun 2021``, ``06/2021``,
  ``Jul'18``); a year alone or "Present" leaves them empty.
- Facts start ``unverified`` with a low confidence (:data:`CODE_CONFIDENCE`).
"""

from __future__ import annotations

import re

from app.importers.text import MONTHS, collapse

CODE_CONFIDENCE = 0.5

CODE_PARSER_WARNING = (
    "AI extraction is not available, so these facts are drafts copied word for word from your "
    "text by a simple parser. Check each one against your records, fix or delete it, and verify "
    "it before it can go on a resume. Add anything missing by form."
)

# --------------------------------------------------------------------------- headings

# (section, patterns) in priority order: the first match wins ("ACADEMIC PROJECT" is a
# project heading, "ACADEMIC QUALIFICATION" an education heading).
_SECTIONS: list[tuple[str, re.Pattern]] = [
    (
        "ignore",
        re.compile(
            r"\b(declaration|personal|hobbies|hobby|interests|references?|"
            r"objective|biodata|bio-data)\b"
        ),
    ),
    (
        "positions",
        re.compile(
            r"\b(positions? of responsibility|extra[- ]?curricular|"
            r"leadership|volunteer\w*|co[- ]?curricular)\b"
        ),
    ),
    ("projects", re.compile(r"\bprojects?\b")),
    (
        "experience",
        re.compile(
            r"\b(experi[ae]nce|employment|internships?|work history|"
            r"career history)\b"
        ),
    ),
    (
        "education",
        re.compile(
            r"\b(education\w*|academic qualifications?|"
            r"educational qualifications?|qualifications?|academics?)\b"
        ),
    ),
    ("skills", re.compile(r"\b(skills?|technologies|tech stack|competenc\w*|expertise)\b")),
    ("certifications", re.compile(r"\b(certifications?|certificates?|courses|trainings?)\b")),
    (
        "awards",
        re.compile(
            r"\b(achievements?|acheivements?|awards?|honou?rs|"
            r"accomplishments?)\b"
        ),
    ),
    ("summary", re.compile(r"\b(summary|profile|about me|strengths?|highlights)\b")),
]
_HEADING_MAX_WORDS = 7

# A line holding only a page footer, a redaction mark or punctuation is skipped.
_SKIP_LINE_RE = re.compile(r"^(page \d+( of \d+)?|\d+|[\W_]*)$", re.I)

# Bullet glyphs (including the private-use glyphs Word symbol fonts leave in PDF text).
_BULLET_RE = re.compile(r"^\s*(?:[-*•●▪■◦‣⁃►▸➢➤✓✔→·o]|[\uf000-\uf0ff\x7f])\s+")
_NUMBERED_RE = re.compile(r"^\s*\(?\d{1,2}[.)]\s+")

# ----------------------------------------------------------------------------- dates

_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = (
    rf"(?:{_MON}\s*[',’]?\s*(?:19|20)?\d{{2}}"  # Jun 2021, Jul'18
    r"|\d{1,2}[/.-]\d{1,2}[/.-](?:19|20)\d{2}"  # 15/05/2025
    r"|\d{1,2}[/.-](?:19|20)\d{2}"  # 06/2021
    r"|(?:19|20)\d{2})"  # 2021
)
_END = rf"(?:{_DATE}|present|till\s*date|till\s*now|current(?:ly)?|now|ongoing|today|\d{{2}})"
RANGE_RE = re.compile(rf"(?i)(?<![\w/])({_DATE})\s*(?:-|–|—|to|till|until)\s*({_END})(?![\w/])")

_LABEL_RE = re.compile(r"^([A-Za-z][A-Za-z ./&()-]{0,30}?)\s*:\s*(.*)$")

_ORG_RE = re.compile(
    r"(?i)\b(pvt|private|ltd|limited|llp|inc|corp|corporation|technologies|technology|"
    r"solutions|services|systems|software|labs|infotech|infosystems|consulting|bank|"
    r"centre|center|group|gmbh|plc|co\.)\b"
)
_SCHOOL_RE = re.compile(
    r"(?i)\b(college|institute|university|school|vidyalaya|vidya|mandir|academy|iit|nit|"
    r"polytechnic)\b"
)
_TERMINAL_RE = re.compile(r"[.!?:;)]$")

# Labels inside experience/projects: what each one becomes.
_TITLE_LABELS = {"designation", "role", "position", "title of role"}
_PROJECT_LABELS = {"project", "product", "title", "project title", "project name"}
_BULLET_LABELS = {"client", "environment", "responsibilities", "role description"}

# Labels in a skills section that are not skills (a two-column "snapshot" box).
_NOT_SKILL_LABELS = {
    "total exp.", "total exp", "total experience", "experience", "exp", "current role", "role",
    "current location", "location", "domain", "domains", "certifications", "certification",
    "team size", "last updated", "notice period", "current ctc", "expected ctc", "ctc",
    "industry", "designation", "current company", "company", "languages known",
}  # fmt: skip
_SKILL_LABEL_WORDS = {
    "languages", "language", "programming", "frameworks", "framework", "databases", "database",
    "tools", "tool", "others", "other", "cloud", "messaging", "methodology", "methodologies",
    "web", "technologies", "technology", "platforms", "platform", "libraries", "os",
    "operating", "systems", "skills", "technical", "devops", "testing", "frontend", "backend",
    "scripting", "ide", "ides", "version", "control", "core", "soft", "data", "ml", "ai",
}  # fmt: skip

# A sentence "has a verb" when it holds one of these words or a past-tense "-ed" word.
_VERBS = {
    "am", "is", "are", "was", "were", "be", "been", "have", "has", "had", "do", "did", "does",
    "work", "works", "worked", "working", "use", "used", "using", "build", "built", "make",
    "made", "wrote", "write", "writes", "lead", "led", "leads", "manage", "manages", "got",
    "get", "take", "took", "run", "ran", "own", "owns", "review", "reviews", "ship",
    "shipped", "fix", "fixes", "handle", "handles", "set", "moved", "move", "came", "went",
    "became", "joined", "join", "left", "know", "help", "helps", "touched", "changed",
    "mentor", "mentored", "hired", "screened",
    "drove", "reached", "organised", "organized",
    "added", "found", "improved", "reduced", "saved", "cleared", "issued", "rewrote", "say",
    "says", "means", "tested", "deploy", "deployed", "design", "designed", "teach", "taught",
}  # fmt: skip


def _norm_heading(line: str) -> str:
    return re.sub(r"[^a-z ]+", " ", line.lower()).strip()


def heading_section(line: str) -> str | None:
    """The section a heading line opens, or None when the line is not a heading."""
    raw = line.strip().rstrip(":").strip()
    if not raw or len(raw) > 70 or re.search(r"\d", raw) or ":" in raw:
        return None
    words = _norm_heading(raw).split()
    if not words or len(words) > _HEADING_MAX_WORDS:
        return None
    letters = [c for c in raw if c.isalpha()]
    upper = bool(letters) and all(c.isupper() for c in letters)
    titled = all(w[:1].isupper() for w in raw.split() if w[:1].isalpha() and len(w) > 3)
    if not (upper or line.strip().endswith(":") or (titled and len(words) <= 4)):
        return None
    text = " ".join(words)
    for section, pattern in _SECTIONS:
        if pattern.search(text):
            return section
    return "ignore" if upper else None


# ------------------------------------------------------------------------------ dates


def _to_month(value: str) -> str | None:
    """``YYYY-MM`` when ``value`` states a month and a year, else None (never guessed)."""
    v = value.strip().lower()
    m = re.fullmatch(r"\d{1,2}[/.-](\d{1,2})[/.-]((?:19|20)\d{2})", v)
    if m:
        month, year = int(m.group(1)), int(m.group(2))
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None
    m = re.fullmatch(r"(\d{1,2})[/.-]((?:19|20)\d{2})", v)
    if m:
        month, year = int(m.group(1)), int(m.group(2))
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None
    m = re.fullmatch(r"([a-z]{3,9})\.?\s*[',’]?\s*((?:19|20)?\d{2})", v)
    if m:
        month = MONTHS.get(m.group(1)) or MONTHS.get(m.group(1)[:3])
        year = m.group(2)
        if len(year) == 2:
            year = "20" + year if int(year) < 50 else "19" + year
        return f"{int(year):04d}-{int(month):02d}" if month else None
    return None


def date_range(line: str) -> tuple[str | None, str | None, re.Match | None]:
    m = RANGE_RE.search(line)
    if not m:
        return None, None, None
    return _to_month(m.group(1)), _to_month(m.group(2)), m


# ----------------------------------------------------------------------------- lines


def _strip_marker(line: str) -> tuple[str, bool]:
    """(line without a leading bullet glyph or list number, whether it had a glyph)."""
    m = _BULLET_RE.match(line)
    if m:
        return line[m.end() :].strip(), True
    m = _NUMBERED_RE.match(line)
    if m:
        return line[m.end() :].strip(), False
    return line.strip(), False


def _label(line: str) -> tuple[str, str] | None:
    m = _LABEL_RE.match(line)
    if not m or len(m.group(1).split()) > 4:
        return None
    return m.group(1).strip().lower().rstrip("."), m.group(2).strip()


def _segments(line: str) -> list[str]:
    parts = re.split(r"\s*[|,]\s*|\s+[–—-]\s+", line)
    return [p.strip(" ()") for p in parts if p.strip(" ()")]


_STRONG_ORG_RE = re.compile(r"(?i)\b(pvt|private|ltd|limited|llp|inc|corp|gmbh|plc)\b")


def _org_of(text: str, pattern: re.Pattern = _ORG_RE) -> str | None:
    segs = _segments(text)
    if pattern is _ORG_RE:
        for seg in segs:
            if _STRONG_ORG_RE.search(seg):
                return seg
    for seg in segs:
        if pattern.search(seg):
            return seg
    return None


def _is_continuation(prev: str, line: str) -> bool:
    """A wrapped line: the previous one ends mid-sentence or this one starts lower-case."""
    if RANGE_RE.search(line) or _label(line):
        return False
    return (
        line[:1].islower()
        or bool(prev)
        and prev.rstrip()[-1:] in ",&/-("
        or (not _TERMINAL_RE.search(prev.rstrip()) and line[:1].isdigit())
    )


def _has_verb(sentence: str) -> bool:
    words = re.findall(r"[a-z]+", sentence.lower())
    return any(w in _VERBS or (len(w) > 4 and w.endswith("ed")) for w in words)


def _words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+", text))


# --------------------------------------------------------------------------- parser


class _Parser:
    def __init__(self) -> None:
        self.facts: list[dict] = []
        self.org: str | None = None  # current employer in an experience section
        self.title: str | None = None
        self.project: str | None = None

    def add(self, ftype: str, text: str, **extra) -> dict:
        text = collapse(text)
        fact = {
            "type": ftype,
            "text": text,
            "source_quote": text,
            "organization": extra.get("organization"),
            "title": extra.get("title"),
            "start_date": extra.get("start_date"),
            "end_date": extra.get("end_date"),
            "metrics": [],
            "skills": extra.get("skills") or [],
            "confidence": CODE_CONFIDENCE,
        }
        if extra.get("where"):
            fact["_where"] = extra["where"]
        self.facts.append(fact)
        return fact

    # -- items: a list of (text, had_glyph) after joining wrapped lines
    @staticmethod
    def items(lines: list[str]) -> list[tuple[str, bool]]:
        out: list[tuple[str, bool]] = []
        for raw in lines:
            text, glyph = _strip_marker(raw)
            if not text:
                continue
            if out and not glyph and not _NUMBERED_RE.match(raw):
                prev_text, prev_glyph = out[-1]
                if (prev_glyph or not RANGE_RE.search(prev_text)) and _is_continuation(
                    prev_text, text
                ):
                    out[-1] = (f"{prev_text} {text}", prev_glyph)
                    continue
            out.append((text, glyph))
        return out

    # -- sections
    def experience(self, lines: list[str]) -> None:
        items = self.items(lines)
        for i, (text, glyph) in enumerate(items):
            start, end, m = date_range(text) if not glyph else (None, None, None)
            label = None if glyph else _label(text)
            if m is not None and not label:
                self._role_line(text, start, end, m, items[i + 1 :])
                continue
            if label:
                key, value = label
                if key in _TITLE_LABELS and value:
                    self.title = re.sub(r"\s*\(.*$", "", value).strip() or self.title
                    self.add("role", text, organization=self.org, title=self.title)
                elif key in _PROJECT_LABELS and value:
                    self.add(
                        "project",
                        text,
                        organization=self.org,
                        title=re.sub(r"\s*\(.*$", "", value).strip(),
                    )
                elif key in _BULLET_LABELS and value:
                    self.add("bullet", text, organization=self.org, title=self.title)
                continue
            if text.startswith("(") or (
                self.title and (text == self.title or text.startswith(self.title + " ("))
            ):
                continue
            m2 = re.search(r"(?i)\bworking as (?:an? )?(.+?) (?:in|at|with) (.+?)[,.]", text)
            if m2:
                self.add("role", text, title=m2.group(1), organization=m2.group(2))
                continue
            if _words(text) >= 2 and (glyph or _words(text) >= 3):
                self.add("bullet", text, organization=self.org, title=self.title)

    def _role_line(self, text: str, start, end, m: re.Match, rest) -> None:
        before = text[: m.start()].strip(" ,|(–—-")
        org = _org_of(before)
        title = None
        if org:
            segs = _segments(before)
            idx = segs.index(org)
            title = segs[idx - 1] if idx > 0 else None
            self.org = org
            # The title on the next line ("Backend Engineer"), unless it is a bullet or label.
            if title is None and rest:
                nxt, glyph = rest[0]
                if (
                    not glyph
                    and not _label(nxt)
                    and not RANGE_RE.search(nxt)
                    and (1 <= _words(re.sub(r"\(.*$", "", nxt)) <= 5)
                ):
                    title = re.sub(r"\s*\(.*$", "", nxt).strip() or None
                    if "(" in nxt:
                        self.add("role", nxt, organization=org, title=title)
        else:
            segs = _segments(before)
            if len(segs) >= 2 and self.org is None:
                self.org, title = segs[0], segs[1]
            else:
                title = segs[0] if segs else None
        self.title = title
        self.add(
            "role", text, organization=org or self.org, title=title, start_date=start, end_date=end
        )

    def projects(self, lines: list[str]) -> None:
        for text, glyph in self.items(lines):
            label = None if glyph else _label(text)
            if label:
                key, value = label
                if key in _PROJECT_LABELS and value:
                    self.project = re.sub(r"\s*\(.*$", "", value).strip()
                    self.add("project", text, title=self.project)
                continue
            if glyph:
                self.add("bullet", text, title=self.project)
                continue
            start, end, _ = date_range(text)
            self.project = re.split(r"\s*[(–—]|\s-\s(?=[A-Z][a-z]+ [a-z])", text)[0].strip()
            self.add("project", text, title=self.project or None, start_date=start, end_date=end)

    def education(self, lines: list[str]) -> None:
        entries: list[str] = []
        for text, _glyph in self.items(lines):
            if not re.search(r"\d", text):
                continue  # a table header ("Course Institute Year Marks")
            grade_only = re.match(r"(?i)^(cgpa|gpa|cpi|sgpa|percentage|marks|score|grade)\b", text)
            if grade_only and entries:
                entries[-1] = f"{entries[-1]} {text}"
            else:
                entries.append(text)
        for text in entries:
            segs = _segments(text)
            title = segs[0] if len(segs) > 1 and _words(segs[0]) <= 8 else None
            if title and re.search(r"\d", title):
                title = None
            # Month-year dates only (``YYYY-MM``); a bare year is never turned into a month.
            start, end, _ = date_range(text)
            self.add(
                "education",
                text,
                title=title,
                organization=_org_of(text, _SCHOOL_RE),
                start_date=start,
                end_date=end,
            )

    def skills(self, lines: list[str]) -> None:
        for raw in lines:
            text, _ = _strip_marker(raw)
            for label, values in _skill_groups(text):
                if label is not None and label in _NOT_SKILL_LABELS:
                    continue
                if label is not None and not (set(label.split()) & _SKILL_LABEL_WORDS):
                    continue
                for item in _split_skills(values):
                    self.add("skill", item, skills=[item])

    def certifications(self, lines: list[str]) -> None:
        for text, _ in self.items(lines):
            if _words(text) < 2:
                continue
            parts = re.split(r"\s+[–—-]\s+", text, maxsplit=1)
            if len(parts) == 1:
                parts = text.split(",", 1)
            title = parts[0].strip() if len(parts) > 1 else None
            self.add(
                "certification",
                text,
                title=title,
                organization=_org_of(parts[1]) if len(parts) > 1 else None,
            )

    def awards(self, lines: list[str]) -> None:
        for text, _ in self.items(lines):
            if _words(text) >= 2:
                self.add("award", text)

    def summary(self, lines: list[str]) -> None:
        for text, glyph in self.items(lines):
            if _label(text) and not glyph:
                continue
            m = re.search(r"(?i)\bworking as (?:an? )?(.+?) (?:in|at|with) (.+?)[,.]", text)
            if m:
                self.add("role", text, title=m.group(1), organization=m.group(2))
            elif _words(text) >= 3:
                self.add("bullet", text)

    def positions(self, lines: list[str]) -> None:
        for text, _ in self.items(lines):
            for sentence in _sentences(text):
                if _words(sentence) < 2:
                    continue
                start, end, m = date_range(sentence)
                head = sentence[: m.start()] if m else ""
                if m and "," in head:
                    segs = _segments(head)
                    self.add(
                        "role",
                        sentence,
                        title=segs[0],
                        organization=", ".join(segs[1:]) or None,
                        start_date=start,
                        end_date=end,
                    )
                else:
                    self.add("bullet", sentence)


def _sentences(text: str) -> list[str]:
    """Split on ". " before a capital letter (exact spans, nothing merged)."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return [p.strip() for p in parts if p.strip()]


def _skill_groups(text: str) -> list[tuple[str | None, str]]:
    """``[(label or None, values)]``; a second "Label : value" pair glued on by a two-column
    layout ("Languages : Java, SQL Total Exp. : 7.8 Yrs") is split off as its own group."""
    label = _label(text)
    if not label:
        return [(None, text)]
    key, rest = label
    groups: list[tuple[str | None, str]] = []
    while True:
        m = None
        for cand in re.finditer(r"\s:\s|\s?:\s", rest):
            before = rest[: cand.start()].split()
            for n in (3, 2, 1):
                if len(before) > n:
                    tail = " ".join(before[-n:]).lower().rstrip(".")
                    if (
                        tail in _NOT_SKILL_LABELS
                        or tail in {w for w in _SKILL_LABEL_WORDS}
                        or tail.rstrip(".") + "." in _NOT_SKILL_LABELS
                    ):
                        m = (len(" ".join(before[:-n])), tail, cand.end())
                        break
            if m:
                break
        if not m:
            groups.append((key, rest))
            return groups
        cut, tail, after = m
        groups.append((key, rest[:cut]))
        key, rest = tail, rest[after:]


def _split_skills(values: str) -> list[str]:
    """Split on commas, pipes and semicolons outside brackets; drop empties and bare numbers."""
    out, depth, cur = [], 0, ""
    for ch in values:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ",|;":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    items = []
    for item in out:
        item = item.strip(" .\t")
        if item.lower().startswith("and "):
            item = item[4:].strip()
        if item and re.search(r"[A-Za-z]", item) and len(item) <= 40:
            items.append(item)
    return items


def parse_resume(text: str) -> list[dict]:
    """Draft fact proposals (``extracted_facts`` items) copied word for word from ``text``."""
    sections: list[tuple[str, list[str]]] = []
    current: str | None = None  # None: the header block above the first heading
    for raw in text.splitlines():
        line = raw.strip()
        if not line or "[redacted]" in line.lower() or _SKIP_LINE_RE.match(line):
            continue
        section = heading_section(line)
        if section is not None:
            current = section
            sections.append((section, []))
            continue
        if current is not None and current != "ignore":
            sections[-1][1].append(line)
    parser = _Parser()
    for section, lines in sections:
        if section in ("ignore",) or not lines:
            continue
        parser.org = parser.title = parser.project = None
        getattr(parser, section)(lines)
    return parser.facts


_NOTE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=\S)|\s+-\s+(?=[a-z])")
_NOTE_ABBREV_RE = re.compile(r"(?i)(?:\b(?:pvt|ltd|sr|jr|dr|mr|ms|no|vs|etc|approx)|\b[a-z])\.$")


def _note_sentences(line: str) -> list[str]:
    """Sentences of a note line (lower-case notes too), each an exact span; a leading topic
    ("kafka - used kafka ...") is split off. Abbreviations ("Pvt.", "approx.") do not split."""
    out: list[str] = []
    for part in _NOTE_SPLIT_RE.split(line):
        part = part.strip()
        if not part:
            continue
        if out and _NOTE_ABBREV_RE.search(out[-1]):
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    for i, sentence in enumerate(out):
        text, _ = _strip_marker(sentence)
        out[i] = text.strip()
    return [s for s in out if s and s.count("(") == s.count(")") and not s.startswith("(")]


# A brain dump mixes facts with notes to whoever writes the CV. These are never drafted:
# talk about the CV/profile/tool, requests and instructions, doubts and hedges, conflicting
# records ("X but Y"), negations ("didnt", "never"), and career-timeline lines (joined/became,
# which are role facts, not bullets).
_META_RE = re.compile(
    r"(?i)\b(?:cv|resume|linkedin|recruiter|offer letter|relieving letter|self review|"
    r"appraisal notes|pls|please|dont|don't|do not|wont|won't|didnt|didn't|havent|haven't|"
    r"never|not mine|not me|honestly|tbh|lol|i think|not sure|idk|will check|should i|"
    r"mostly|roughly|expired|says|but|joined|became|title is)\b"
)
_MIN_NOTE_WORDS = 7  # shorter lines must name the candidate or a number to stand alone
_SHORT_OK_RE = re.compile(r"(?i)\b(?:i|we|me|my)\b|\d")
_CONTEXT_START_RE = re.compile(r"(?i)^(?:this|that|it|which|also)\b")


def _is_note_to_writer(sentence: str) -> bool:
    """True for a brain-dump sentence that is not a self-contained fact about the candidate."""
    return (
        _words(sentence) < 3
        or (_words(sentence) < _MIN_NOTE_WORDS and not _SHORT_OK_RE.search(sentence))
        or bool(_CONTEXT_START_RE.search(sentence))
        or sentence.rstrip().endswith(("?", ":"))
        or "??" in sentence
        or bool(_META_RE.search(sentence))
    )


def parse_braindump(text: str) -> list[dict]:
    """One bullet per sentence or line that has a verb, in the candidate's exact words."""
    facts = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or "[redacted]" in line.lower() or line.startswith(("=", "#")):
            continue
        for sentence in _note_sentences(line):
            if not _has_verb(sentence) or _is_note_to_writer(sentence):
                continue
            facts.append(
                {
                    "type": "bullet",
                    "text": collapse(sentence),
                    "source_quote": collapse(sentence),
                    "organization": None,
                    "title": None,
                    "start_date": None,
                    "end_date": None,
                    "metrics": [],
                    "skills": [],
                    "confidence": CODE_CONFIDENCE,
                }
            )
    return facts


def parse_text(text: str, kind: str) -> list[dict]:
    """Proposals for a source of ``kind`` (pdf, docx or braindump)."""
    return parse_braindump(text) if kind == "braindump" else parse_resume(text)


__all__ = [
    "CODE_CONFIDENCE",
    "CODE_PARSER_WARNING",
    "parse_braindump",
    "parse_resume",
    "parse_text",
]
