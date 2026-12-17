"""Small, deterministic text helpers shared by the importers (no AI, no I/O).

The whitespace and number rules match ``fixtures/check_fixtures.py``, so a quote or metric the
fixture checker accepts is one the importers accept too.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

WS_RE = re.compile(r"\s+")
# A number read whole: "1,20,000" is 120000 only, never 1, 20 or 0 (same as the fixture checker).
NUM_RE = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")

MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
MONTH_YEAR_RE = re.compile(r"^\s*([A-Za-z]{3,9})\.?\s+(\d{4})\s*$")
YEAR_MONTH_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")


def collapse(text: str) -> str:
    """Collapse every whitespace run (spaces, tabs, newlines, NBSP) to one space, and strip."""
    return WS_RE.sub(" ", text).strip()


def quote_in(quote: str, source: str) -> bool:
    """True if ``quote`` is an exact span of ``source`` after whitespace collapsing."""
    q = collapse(quote)
    return bool(q) and q in collapse(source)


# ----------------------------------------------------------------------------- numbers

# Fiscal-year labels (FY24, FY 2023-24) are reporting periods, not claims: they may appear in a
# fact's text without being in its quote. Every other number, years included, must be backed.
_FY_RE = re.compile(r"(?i)\bFY\s*'?\d{2,4}(?:\s*[-/]\s*\d{2,4})?\b")

NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "dozen": 12,
    "hundred": 100,
    "thousand": 1000,
}
_NUMBER_WORD_RE = re.compile(r"(?i)(?<![\w-])(" + "|".join(NUMBER_WORDS) + r")(?![\w-])")

# Scale words after a number are part of its value: "10k" is 10000, "1.2 cr" is 12000000.
SCALES = {
    "k": 1e3,
    "thousand": 1e3,
    "lakh": 1e5,
    "lakhs": 1e5,
    "lac": 1e5,
    "lacs": 1e5,
    "l": 1e5,
    "lpa": 1e5,
    "cr": 1e7,
    "crore": 1e7,
    "crores": 1e7,
    "m": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "millions": 1e6,
    "bn": 1e9,
    "b": 1e9,
    "billion": 1e9,
}
# Markers that change what a number means: "30%" is not "30 ms" and not "30x".
MARKERS = {"%": "%", "percent": "%", "x": "x", "ms": "ms"}

_NUMBER_RE = re.compile(
    r"(?<![\d.,])(?P<num>\d+(?:,\d+)*(?:\.\d+)?)(?P<plus>\+)?"
    r"(?:\s*(?P<marker>%|percent\b|x(?![A-Za-z0-9])|ms(?![A-Za-z0-9]))"
    r"|\s*(?P<scale>k|thousand|lakhs?|lacs?|lpa|l|crores?|cr|millions?|mn|m|billion|bn|b)"
    r"(?![A-Za-z0-9]))?",
    re.IGNORECASE,
)
# "2022-26" is the year range 2022 to 2026.
_YEAR_RANGE_RE = re.compile(r"(?<!\d)((?:19|20)\d\d)\s*[-\u2013/]\s*(\d{2})(?!\d)")


@dataclass(frozen=True)
class Number:
    """A number as written: ``raw`` digits, ``value`` with its scale applied, and a marker."""

    raw: float
    value: float
    marker: str  # "%", "x", "ms" or ""
    scaled: bool


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def words_to_digits(text: str) -> str:
    """Number words as digits ("team of four" -> "team of 4"); "a dozen" -> "12"."""
    text = re.sub(r"(?i)\ba\s+dozen\b", "12", text)
    return _NUMBER_WORD_RE.sub(lambda m: str(NUMBER_WORDS[m.group(1).lower()]), text)


# Day and month numbers inside a date are not claims: "15/05/2025" and "07/2021" state a year.
_DMY_RE = re.compile(r"(?<![\d.])\d{1,2}[/.-]\d{1,2}[/.-]((?:19|20)\d{2})(?!\d)")
_MY_RE = re.compile(r"(?<![\d.])\d{1,2}[/-]((?:19|20)\d{2})(?!\d)")
# "Jul'18", "oct '23": a two-digit year.
_SHORT_YEAR_RE = re.compile(r"(?<!['\d])'(\d{2})(?!\d)")


def normalise_dates(text: str) -> str:
    """Dates written with numbers reduced to their year ("07/2021" -> "2021", "'23" -> "2023")."""
    text = _DMY_RE.sub(r"\1", text)
    text = _MY_RE.sub(r"\1", text)
    return _SHORT_YEAR_RE.sub(
        lambda m: ("20" if int(m.group(1)) <= 50 else "19") + m.group(1), text
    )


def parse_numbers(text: str) -> list[Number]:
    """Every number stated in ``text`` (number words included), with scale and marker."""
    text = normalise_dates(words_to_digits(text))
    out: list[Number] = []
    for m in _NUMBER_RE.finditer(text):
        try:
            raw = float(m.group("num").replace(",", ""))
        except ValueError:
            continue
        marker = MARKERS.get((m.group("marker") or "").lower(), "")
        scale_word = (m.group("scale") or "").lower()
        # "l", "b" and "m" are scales only right after the digits ("18L", "2B", "5M").
        if scale_word in ("l", "b", "m") and m.start("scale") != m.end(
            "plus" if m.group("plus") else "num"
        ):
            scale_word = ""
        scale = SCALES.get(scale_word, 1.0)
        out.append(Number(raw, raw * scale, marker, scale != 1.0))
    for m in _YEAR_RANGE_RE.finditer(text):
        start, end2 = int(m.group(1)), int(m.group(2))
        full = (start // 100) * 100 + end2
        if full > start:
            out.append(Number(float(full), float(full), "", False))
    return out


def numbers_in(text: str) -> set[float]:
    """Raw and scaled values of every number in ``text``."""
    out: set[float] = set()
    for n in parse_numbers(text):
        out.add(n.raw)
        out.add(n.value)
    return out


def number_in(value: float, text: str) -> bool:
    return any(_close(float(value), x) for x in numbers_in(text))


def _supports(claim: Number, backing: list[Number]) -> bool:
    for b in backing:
        if claim.marker and claim.marker != b.marker:
            continue
        if _close(claim.value, b.value):
            return True
        # An unscaled number matches the digits as written ("10" in "10 users").
        if not claim.scaled and not b.scaled and _close(claim.raw, b.raw):
            return True
    return False


def unsupported_numbers(text: str, quote: str) -> list[float]:
    """Numbers in ``text`` that ``quote`` does not state with the same scale and marker.

    "10k users" is not backed by "10 users"; "ten engineers" is not backed by "team of 4";
    "30%" is not backed by "30 ms". Years count as numbers; only FY labels are exempt.
    """
    backing = parse_numbers(quote)
    out: list[float] = []
    for n in parse_numbers(_FY_RE.sub(" ", text)):
        if not _supports(n, backing) and n.value not in out:
            out.append(n.value)
    return sorted(out)


def _scale_in_unit(unit: str) -> float:
    for token in re.findall(r"[a-z]+", unit.lower()):
        if token in SCALES and token not in ("l", "b", "m"):
            return SCALES[token]
    return 1.0


def _marker_in_unit(unit: str) -> str:
    u = unit.strip().lower()
    if "%" in u or "percent" in u:
        return "%"
    if re.fullmatch(r"x|times|x\s+\w.*", u):
        return "x"
    if re.match(r"ms\b|milliseconds?\b", u):
        return "ms"
    return ""


def metric_supported(value: float, unit: str, quote: str) -> bool:
    """True if ``quote`` states ``value`` with the unit's scale ("thousand", "k", "lakh", ...)
    and marker (%, x, ms)."""
    backing = parse_numbers(quote)
    marker = _marker_in_unit(unit or "")
    scale = _scale_in_unit(unit or "")
    for b in backing:
        if marker and b.marker != marker:
            continue
        if scale != 1.0:
            if _close(float(value) * scale, b.value):
                return True
            continue
        if _close(float(value), b.value) or (not b.scaled and _close(float(value), b.raw)):
            return True
    return False


# ----------------------------------------------------------------------------- terms

_STOPWORDS = {
    "a", "an", "and", "the", "of", "in", "on", "at", "for", "to", "with", "by", "from", "as",
    "is", "was", "were", "be", "been", "or", "it", "its", "my", "our", "we", "i", "me", "this",
    "that", "into", "per", "via", "using", "used", "use", "also", "etc", "till", "until",
}  # fmt: skip


def term_in(term: str, text: str) -> bool:
    """``term`` written in ``text``, ignoring case, word-bounded; spaces, dots and hyphens in
    the term may be written differently ("Spring Boot" / "spring-boot", "Node.js" / "NodeJS")."""
    parts = [p for p in re.split(r"[\s._/-]+", term.strip()) if p]
    if not parts:
        return False
    body = r"[\s._/-]*".join(re.escape(p) for p in parts)
    lead = r"(?<![A-Za-z0-9])" if parts[0][0].isalnum() else ""
    tail = r"(?![A-Za-z0-9+#])" if parts[-1][-1].isalnum() else ""
    return re.search(rf"(?i){lead}{body}{tail}", text) is not None


def content_tokens(text: str) -> list[str]:
    """Lower-case words of 2+ letters that carry meaning (stopwords and numbers left out)."""
    return [t for t in re.findall(r"[a-z][a-z+#]+", (text or "").lower()) if t not in _STOPWORDS]


# Abbreviations common in Indian resumes and notes, so "people mgmt" backs "People management".
ABBREVIATIONS = {
    "mgmt": "management",
    "mgr": "manager",
    "dev": "developer",
    "devs": "developers",
    "engg": "engineering",
    "eng": "engineering",
    "exp": "experience",
    "yrs": "years",
    "yr": "year",
    "sr": "senior",
    "jr": "junior",
    "tl": "technical lead",
    "pm": "project manager",
    "dept": "department",
    "govt": "government",
    "frnds": "friends",
    "approx": "approximately",
    "perf": "performance",
    "recon": "reconciliation",
    "txn": "transaction",
    "txns": "transactions",
    "prod": "production",
    "env": "environment",
    "config": "configuration",
    "db": "database",
    "sem": "semester",
    "dsa": "data structures and algorithms",
    "ml": "machine learning",
    "k8s": "kubernetes",
    "cert": "certification",
    "certs": "certifications",
    "infra": "infrastructure",
    "svc": "service",
    "svcs": "services",
}


def expand_abbreviations(text: str) -> str:
    """``text`` with known abbreviations written out (the original words are replaced)."""
    return re.sub(
        r"(?i)(?<![A-Za-z0-9])(" + "|".join(map(re.escape, ABBREVIATIONS)) + r")(?![A-Za-z0-9])",
        lambda m: ABBREVIATIONS[m.group(1).lower()],
        text or "",
    )


def backing_words(backing: str) -> set[str]:
    """Lower-case words of ``backing``, plus the written-out form of its abbreviations."""
    raw = (backing or "").lower()
    return set(re.findall(r"[a-z][a-z+#]+", raw)) | set(
        re.findall(r"[a-z][a-z+#]+", expand_abbreviations(raw))
    )


def word_backed(token: str, words: set[str]) -> bool:
    """``token`` is in ``words``, shares its first 4 letters with one ("built" / "build"), or
    starts with one of 3+ letters ("exp" for "experience", "comp" for "computer")."""
    if token in words:
        return True
    if len(token) >= 4 and any(w[:4] == token[:4] for w in words if len(w) >= 4):
        return True
    return any(len(w) >= 3 and token.startswith(w) for w in words)


def tokens_in(text: str, backing: str) -> tuple[int, int]:
    """(content tokens of ``text`` backed by ``backing``, all content tokens of ``text``)."""
    tokens = content_tokens(text)
    words = backing_words(backing)
    return sum(1 for t in tokens if word_backed(t, words)), len(tokens)


# --------------------------------------------------------------------------- dates


def parse_month_year(value: str | None) -> str | None:
    """'Jun 2021' / 'June 2021' -> '2021-06'. A year alone (or anything else) gives None.

    A month is never guessed: a year-only date stays null and the year stays in the fact text.
    """
    if not value:
        return None
    m = MONTH_YEAR_RE.match(value)
    if not m:
        return None
    month = MONTHS.get(m.group(1).lower()[:4]) or MONTHS.get(m.group(1).lower()[:3])
    if month is None:
        return None
    return f"{int(m.group(2)):04d}-{month:02d}"


def iso_to_month(value: str | None) -> str | None:
    """'2024-03-09T13:02:11Z' -> '2024-03'."""
    if not value or not isinstance(value, str):
        return None
    m = re.match(r"^(\d{4})-(\d{2})", value)
    if not m or not YEAR_MONTH_RE.match(f"{m.group(1)}-{m.group(2)}"):
        return None
    return f"{m.group(1)}-{m.group(2)}"


# --------------------------------------------------------------------------- sentences

_ABBREVIATIONS = {
    "pvt",
    "ltd",
    "inc",
    "co",
    "corp",
    "dr",
    "mr",
    "mrs",
    "ms",
    "st",
    "no",
    "vs",
    "approx",
    "sr",
    "jr",
    "dept",
    "govt",
    "engg",
    "univ",
    "b.tech",
    "m.tech",
    "b.e",
    "m.e",
    "e.g",
    "i.e",
    "etc",
    "fig",
    "jan",
    "feb",
    "mar",
    "apr",
    "jun",
    "jul",
    "aug",
    "sep",
    "sept",
    "oct",
    "nov",
    "dec",
}
_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•●▪‣⁃]+|\d{1,2}[.)])\s+")


def split_sentences(cell: str) -> list[str]:
    """Split a free-text cell into sentences that are each an exact span of ``cell``.

    Splits on newlines and on ``. ! ?`` followed by whitespace and an upper-case letter, digit,
    quote or bracket, but not after common abbreviations ("Pvt. Ltd.") or initials ("S.").
    A fragment of under 3 words ("Weekend project.") stays joined to the sentence before it
    on the same line: on its own it states nothing a candidate could verify.
    Leading bullet markers ("- ", "* ", "1. ") are left out of the span.
    """
    out: list[str] = []
    for line in cell.splitlines():
        spans: list[tuple[int, int]] = []
        start = 0
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if ch in ".!?" and i + 1 < n and line[i + 1].isspace():
                j = i + 1
                while j < n and line[j].isspace():
                    j += 1
                if j < n and (line[j].isupper() or line[j].isdigit() or line[j] in "\"'(["):
                    word = re.findall(r"[\w.]+$", line[start:i])
                    last = word[0].lower() if word else ""
                    if ch == "." and (
                        last in _ABBREVIATIONS or (len(last) == 1 and last.isalpha())
                    ):
                        i += 1
                        continue
                    spans.append((start, i + 1))
                    start = j
                    i = j
                    continue
            i += 1
        spans.append((start, n))
        merged: list[tuple[int, int]] = []
        for s, e in spans:
            if merged and len(re.findall(r"[A-Za-z0-9]+", line[s:e])) < 3:
                merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))
        out += [line[s:e] for s, e in merged]
    cleaned = []
    for s in out:
        s = s.strip()
        m = _BULLET_PREFIX_RE.match(s)
        if m:
            s = s[m.end() :].strip()
        if s and re.search(r"[A-Za-z0-9]", s):
            cleaned.append(s)
    return cleaned


# --------------------------------------------------------------------------- skills

# Common tools and skills, matched only when the exact term is written in the text. The source
# spelling is what gets stored. Never used to add a skill the text does not name.
BASE_SKILLS = (
    "Java", "J2EE", "Python", "JavaScript", "TypeScript", "Go", "Golang", "C++", "C#",
    "Kotlin", "Swift", "Ruby", "PHP", "Scala", "Rust", "SQL", "PL/SQL", "Oracle PL/SQL",
    "HTML", "CSS", "Spring", "Spring Boot", "Spring Batch", "Hibernate", "JUnit", "Mockito",
    "Maven", "Gradle", "Node.js", "Node", "Express", "Express.js", "React", "React.js",
    "Angular", "Vue", "Next.js", "Django", "Flask", "FastAPI", "Android", "iOS", "Flutter",
    "TensorFlow", "PyTorch", "Keras", "scikit-learn", "OpenCV", "Pandas", "NumPy", "CNN",
    "MobileNetV2", "Machine Learning", "Deep Learning", "NLP", "Kafka", "Apache Kafka",
    "RabbitMQ", "IBM MQ", "Redis", "BullMQ", "PostgreSQL", "Postgres", "MySQL", "MongoDB",
    "Oracle", "Cassandra", "DynamoDB", "Elasticsearch", "Docker", "Kubernetes", "Helm",
    "Jenkins", "Git", "GitHub Actions", "Terraform", "Ansible", "AWS", "Azure", "GCP",
    "AWS Step Functions", "Lambda", "Autosys", "Linux", "Unix", "REST", "REST APIs",
    "GraphQL", "gRPC", "Microservices", "Jest", "Mocha", "Selenium", "Postman", "JIRA",
    "SonarQube", "Agile", "Scrum", "UPI", "MERN", "Java Swing",
)  # fmt: skip
_TOPIC_ALIASES = {
    "spring-boot": "Spring Boot",
    "spring-batch": "Spring Batch",
    "nodejs": "Node.js",
    "reactjs": "React",
    "react": "React",
    "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL",
    "mongodb": "MongoDB",
    "mysql": "MySQL",
    "tensorflow": "TensorFlow",
    "flask": "Flask",
    "kafka": "Kafka",
    "python": "Python",
    "java": "Java",
    "express": "Express",
    "redis": "Redis",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "cnn": "CNN",
    "aws": "AWS",
    "django": "Django",
    "opencv": "OpenCV",
    "cpp": "C++",
    "typescript": "TypeScript",
    "javascript": "JavaScript",
}


def topic_skill(topic: str) -> str | None:
    """A GitHub topic as a skill name, only for topics that name a known tool."""
    return _TOPIC_ALIASES.get(topic.strip().lower())


def find_skills(text: str, extra: tuple[str, ...] | list[str] = ()) -> list[str]:
    """Skills named in ``text``, spelled as in the text, longest match first, in text order."""
    terms = sorted({t for t in (*BASE_SKILLS, *extra) if t and t.strip()}, key=len, reverse=True)
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []
    for term in terms:
        pattern = re.compile(rf"(?i)(?<![\w+#.]){re.escape(term)}(?![\w+#]|\.\w)")
        for m in pattern.finditer(text):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), m.group(0)))
    seen: set[str] = set()
    out = []
    for _, name in sorted(found):
        key = name.lower()
        if key not in seen:
            seen.add(key)
            out.append(name)
    return out


def skill_key(skill: str) -> str:
    """Compare skills ignoring case, spacing and punctuation, keeping + and #."""
    return re.sub(r"[^a-z0-9+#]", "", skill.lower())


# --------------------------------------------------------------------------- metrics

_STOP = {
    "to", "from", "of", "out", "and", "in", "by", "for", "the", "a", "an", "with", "per", "on",
    "at", "as", "or", "than", "into", "vs", "is", "was", "were", "i", "we",
}  # fmt: skip
_GRADE_WORDS = ("CGPA", "GPA", "CPI", "SGPA")
_METRIC_RE = re.compile(
    r"(?<![\w.\-/:])(\d+(?:,\d+)*(?:\.\d+)?)(\+)?"
    r"(?:\s*(%)|(ms|hrs?|mins?|secs?|x|k|cr)(?![\w\d])|(?![\w\d]))"
)


def extract_metrics(text: str) -> list[dict]:
    """Numbers stated in ``text`` with their unit, by code. Every value is in ``text``.

    Keeps a number only when it has a unit: a ``%`` sign, a grade word before it ("CGPA 7.6"),
    or a word after it ("300+ corporate customers"). Years and bare numbers are skipped.
    """
    out: list[dict] = []
    for m in _METRIC_RE.finditer(text):
        raw, pct, attached = m.group(1), m.group(3), m.group(4)
        value = float(raw.replace(",", ""))
        if value.is_integer():
            value = int(value)
        before = text[: m.start()].rstrip()
        grade = next((g for g in _GRADE_WORDS if re.search(rf"(?i)\b{g}\s*:?$", before)), None)
        if pct:
            unit = "%"
        elif attached:
            unit = attached
        elif grade:
            unit = grade
        elif re.search(r"(?i)\btop\s*$", before):
            unit = "rank (top N)"
        else:
            if isinstance(value, int) and 1950 <= value <= 2099:
                continue  # a year
            words = re.match(
                r"\s+([A-Za-z][A-Za-z-]*)(?:\s+([A-Za-z][A-Za-z-]*))?", text[m.end() :]
            )
            if not words:
                continue
            first, second = words.group(1), words.group(2)
            if first.lower() in _STOP:
                continue
            unit = first if not second or second.lower() in _STOP else f"{first} {second}"
        metric = {"value": value, "unit": unit}
        if metric not in out:
            out.append(metric)
    return out


# --------------------------------------------------------------------------- normalisation

_ORG_SUFFIX_RE = re.compile(
    r"(?i)\b(?:private|pvt|limited|ltd|llp|inc|incorporated|corp|corporation|co|company|plc|gmbh)\b\.?"
)


def norm(text: str | None) -> str:
    """Lower-case, punctuation-free, whitespace-collapsed form for comparisons."""
    if not text:
        return ""
    return collapse(re.sub(r"[^\w+#]+", " ", text.casefold()))


def norm_org(text: str | None) -> str:
    """Organisation name without legal suffixes or a trailing city ("Acme Pvt. Ltd., Pune")."""
    if not text:
        return ""
    base = text.split(",")[0]
    return norm(_ORG_SUFFIX_RE.sub(" ", base))
