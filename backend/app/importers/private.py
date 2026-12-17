"""Private form answers and biodata, found by code.

- **Private answers** (notice period, current/expected CTC, preferred cities, relocation, work
  authorisation) are never resume facts. They are parsed by regex into ``private_answers`` and the
  lines that hold them are hidden from the AI and from the stored source text.
- **Biodata** (date of birth, father's/mother's name, gender, marital status, religion, caste,
  nationality, full address, photo, declaration, hometown) is dropped: its values are redacted
  before any AI call and any fact about it is discarded with a warning.
"""

from __future__ import annotations

import re

from app.importers.text import collapse

PRIVATE_MARK = "[private]"
BIODATA_MARK = "[redacted]"

# ----------------------------------------------------------------------------- cities

# Indian cities that show up in resumes, keyed by lower-case spelling -> canonical name.
CITY_ALIASES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "navi mumbai": "Navi Mumbai",
    "thane": "Thane",
    "pune": "Pune",
    "hyderabad": "Hyderabad",
    "hyderbad": "Hyderabad",
    "secunderabad": "Secunderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "kolkata": "Kolkata",
    "calcutta": "Kolkata",
    "delhi": "Delhi",
    "new delhi": "New Delhi",
    "noida": "Noida",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "ghaziabad": "Ghaziabad",
    "faridabad": "Faridabad",
    "ahmedabad": "Ahmedabad",
    "gandhinagar": "Gandhinagar",
    "surat": "Surat",
    "vadodara": "Vadodara",
    "jaipur": "Jaipur",
    "indore": "Indore",
    "bhopal": "Bhopal",
    "nagpur": "Nagpur",
    "lucknow": "Lucknow",
    "kanpur": "Kanpur",
    "chandigarh": "Chandigarh",
    "mohali": "Mohali",
    "kochi": "Kochi",
    "cochin": "Kochi",
    "ernakulam": "Kochi",
    "thiruvananthapuram": "Thiruvananthapuram",
    "trivandrum": "Thiruvananthapuram",
    "thrissur": "Thrissur",
    "kozhikode": "Kozhikode",
    "coimbatore": "Coimbatore",
    "madurai": "Madurai",
    "mysuru": "Mysuru",
    "mysore": "Mysuru",
    "mangaluru": "Mangaluru",
    "mangalore": "Mangaluru",
    "visakhapatnam": "Visakhapatnam",
    "vizag": "Visakhapatnam",
    "vijayawada": "Vijayawada",
    "bhubaneswar": "Bhubaneswar",
    "patna": "Patna",
    "ranchi": "Ranchi",
    "guwahati": "Guwahati",
    "dehradun": "Dehradun",
    "goa": "Goa",
    "nashik": "Nashik",
    "aurangabad": "Aurangabad",
    "alappuzha": "Alappuzha",
}
_CITY_RE = re.compile(
    r"(?i)(?<![\w-])("
    + "|".join(sorted(map(re.escape, CITY_ALIASES), key=len, reverse=True))
    + r")(?![\w-])"
)


def find_cities(text: str) -> list[str]:
    """Canonical city names in text order, without repeats."""
    out: list[str] = []
    for m in _CITY_RE.finditer(text):
        city = CITY_ALIASES[m.group(1).lower()]
        if city not in out:
            out.append(city)
    return out


# ----------------------------------------------------------------------------- private answers

_NUM = r"(\d+(?:[.,]\d+)*)"
NOTICE_RE = re.compile(
    rf"(?i)\bnotice(?:\s+period)?\b[^\n\d]{{0,20}}?{_NUM}\s*(days?|months?|mon|weeks?|wks?)\b"
)
NOTICE_IMMEDIATE_RE = re.compile(
    r"(?i)\bnotice(?:\s+period)?\b[^\n]{0,20}?\b(immediate(?:ly)?|nil|none)\b"
)
_MONEY = rf"(?:(?:inr|rs\.?|₹)\s*)?{_NUM}\s*(lpa|lakhs?|lacs?|lac|l\b|cr|crores?|k\b)?"
CURRENT_CTC_RE = re.compile(
    rf"(?i)(?:\b(?:current|present|existing)\s+(?:ctc|salary|package|compensation)\b|"
    rf"\b(?:currently\s+)?(?:drawing|getting|earning|making)\b|\bpackage\s+of\b|"
    rf"\blast[- ]drawn\b)[^\n\d]{{0,15}}?{_MONEY}"
)
CURRENT_CTC_NIL_RE = re.compile(
    r"(?i)\b(?:current|present)\s+(?:ctc|salary|package)\b\s*[:\-–]?\s*"
    r"(nil|none|na|n/a|zero|not applicable)\b"
)
EXPECTED_CTC_RE = re.compile(
    rf"(?i)\b(?:expected(?:\s+(?:ctc|salary|package|compensation))?|expecting|"
    rf"looking\s+for|asking(?:\s+for)?)\b[^\n\d]{{0,15}}?{_MONEY}"
)
# "can join in 45 days", "joining time 30 days", "available to join in 2 weeks"
JOIN_RE = re.compile(
    rf"(?i)\b(?:join|joining)\b[^\n\d]{{0,20}}?{_NUM}\s*(days?|months?|mon|weeks?|wks?)\b"
)
JOIN_IMMEDIATE_RE = re.compile(
    r"(?i)\bimmediate\s+joiner\b|\b(?:can|able\s+to)\s+join\s+immediately\b"
)
# A salary amount: "18 lakhs per annum", "12 L p.a.", "9.5 LPA".
SALARY_AMOUNT_RE = re.compile(
    r"(?i)\b\d+(?:\.\d+)?\s*(?:lpa\b|(?:lakhs?|lacs?|lac|l)\s*(?:per\s+annum|p\.?\s?a\b\.?|"
    r"/\s*(?:yr|year|annum)\b))"
)
RELOCATION_RE = re.compile(r"(?i)\brelocat\w*")
RELOCATION_NO_RE = re.compile(
    r"(?i)\b(?:not|no|never|won'?t|cannot|can'?t|unable to|don'?t want to)\s+(?:be\s+)?"
    r"(?:open\s+to\s+|willing\s+to\s+)?relocat\w*"
)
PREFER_RE = re.compile(r"(?i)\b(?:prefer\w*|only)\b")
WORK_AUTH_RE = re.compile(
    r"(?i)\b(?:citizen\w*|visa|work\s+permit|work\s+authori[sz]ation|green\s+card|h-?1b)\b"
)

# A fact (or a line) about any of these is a private form answer, never a resume fact. Kept
# narrow on purpose: "salary disbursement notifications" or "integrated Visa cards" are work.
PRIVATE_TOPIC_RE = re.compile(
    r"(?i)\bctc\b|\blpa\b|\bin[- ]?hand\b|\btake[- ]home\b|"
    r"\b(?:current|present|expected|existing|my|last[- ]drawn|drawn)\s+(?:annual\s+)?"
    r"(?:salary|package|compensation|pay)\b|"
    r"\bsalary\s*(?:expectations?|[:\-–]\s*\S|(?:of\s+)?(?:inr|rs\.?|₹)?\s*\d)|"
    r"\b(?:drawing|getting|earning|making|package\s+of|looking\s+for|expecting|asking(?:\s+for)?)"
    r"\s+(?:a\s+)?(?:inr|rs\.?|₹)?\s*\d+(?:\.\d+)?\s*(?:lpa|lakhs?|lacs?|lac|l|cr|crores?|k)\b|"
    r"\b\d+(?:\.\d+)?\s*(?:lpa\b|(?:lakhs?|lacs?|lac|l)\s*(?:per\s+annum|p\.?\s?a\b|/\s*(?:yr|year|annum)\b))|"
    r"\b(?:can|able\s+to|will|could)\s+join\b|\bjoin(?:ing)?\s+(?:in|within|after)\s+\d|"
    r"\bjoining\s+(?:time|date)\b|\bimmediate(?:ly)?\s+(?:joiner|available|joining)\b|"
    r"\bavailable\s+(?:from|to\s+join|immediately)\b|\blast\s+working\s+day\b|"
    r"\bnotice\s+period\b|\bserving\s+(?:my\s+)?notice\b|\bbuy-?out\b|"
    r"\b(?:open|willing|ok|okay|ready|happy|able|not|no|can|cannot|can't|won't)\s+(?:to\s+)?"
    r"(?:be\s+)?relocat\w*|\brelocation\s*[:\-–]|\bnot\s+relocating\b|"
    r"\b(?:work|h-?1b|l-?1|employment)\s+visa\b|\b(?:no|need|needs|needed|require[sd]?|have|hold|"
    r"holding|valid)\s+(?:a\s+)?visa\b|\bvisa\s+(?:status|sponsorship|needed|required|issues?)\b|"
    r"\bwork\s+(?:permit|authori[sz]ation)\b|\b(?:indian|us|uk|an?)\s+citizen\b|\bcitizenship\b"
)

# Section headings in notes that mark everything below them as private.
PRIVATE_HEADING_RE = re.compile(
    r"(?i)(?:for\s+forms?\s+only|only\s+for\s+forms?|not\s+for\s+(?:the\s+)?(?:resume|cv)|"
    r"not\s+(?:on\s+|in\s+)?(?:the\s+)?(?:resume|cv)\b|for\s+recruiters?\s+only|private\s+stuff|"
    r"job\s+search\s+stuff)"
)


def _lpa(value: str, unit: str | None) -> float | None:
    try:
        number = float(value.replace(",", ""))
    except ValueError:
        return None
    unit = (unit or "").lower()
    if unit.startswith("cr"):
        number *= 100
    elif unit == "k":
        number = number * 1000 / 100000
    elif not unit and number >= 10000:
        number /= 100000  # rupees per year
    return int(number) if float(number).is_integer() else round(number, 2)


def _amount(value: str) -> float:
    try:
        return float(value.replace(",", ""))
    except ValueError:
        return 0.0


def _to_days(value: str, unit: str) -> int | None:
    try:
        number = float(value.replace(",", ""))
    except ValueError:
        return None
    unit = unit.lower()
    if unit.startswith("mon"):
        number *= 30
    elif unit.startswith("w"):
        number *= 7
    return int(round(number))


def _strip_parens(text: str) -> str:
    return re.sub(r"\([^)]*\)", " ", text)


def parse_private_line(line: str) -> dict:
    """Private answers stated in one line (or one fact's text). Empty dict if none."""
    out: dict = {}
    m = NOTICE_RE.search(line)
    if m:
        days = _to_days(m.group(1), m.group(2))
        if days is not None:
            out["notice_period_days"] = days
    elif NOTICE_IMMEDIATE_RE.search(line):
        out["notice_period_days"] = 0
    if "notice_period_days" not in out:
        m = JOIN_RE.search(line)
        if m:
            days = _to_days(m.group(1), m.group(2))
            if days is not None:
                out["notice_period_days"] = days
        elif JOIN_IMMEDIATE_RE.search(line):
            out["notice_period_days"] = 0
    if CURRENT_CTC_NIL_RE.search(line):
        out["current_ctc_lpa"] = None
    else:
        m = CURRENT_CTC_RE.search(line)
        if m:
            out["current_ctc_lpa"] = _lpa(m.group(1), m.group(2))
    m = EXPECTED_CTC_RE.search(line)
    if m and (
        m.group(2)
        or re.search(r"(?i)\b(?:ctc|salary|package|compensation)\b", line)
        or _amount(m.group(1)) >= 10000
    ):
        out["expected_ctc_lpa"] = _lpa(m.group(1), m.group(2))
    if RELOCATION_RE.search(line):
        out["relocation"] = not bool(RELOCATION_NO_RE.search(line))
    if RELOCATION_RE.search(line) or PREFER_RE.search(line):
        cities = find_cities(_strip_parens(line))
        if cities:
            out["preferred_cities"] = cities
    if WORK_AUTH_RE.search(line):
        out["work_authorization"] = collapse(re.sub(r"^\s*[-*•]+\s*", "", line)).rstrip(".")
    return out


def _is_heading(line: str, prev: str | None) -> bool:
    s = line.strip()
    if not s or s.startswith(("-", "*", "•")) and not re.fullmatch(r"[-=*_]{3,}", s):
        return False
    if re.fullmatch(r"={2,}.*\w.*={2,}", s):
        return True
    if len(s) <= 40 and re.search(r"[A-Za-z]", s) and s == s.upper() and not re.search(r"\d{3}", s):
        return True
    return bool(prev is not None and re.fullmatch(r"[-=_]{3,}", prev.strip()))


def find_private(text: str) -> tuple[dict, set[int]]:
    """Private answers in ``text`` and the indexes of the lines that hold them.

    A line is private when it states a notice period, CTC, relocation or work-authorisation
    answer, or when it sits in a section whose heading says it is not for the resume
    ("private stuff (for forms only, not resume)", "job search stuff (NOT for cv)").
    Lines of a private section are kept verbatim under ``notes``.
    """
    lines = text.splitlines()
    answers: dict = {}
    private_idx: set[int] = set()
    notes: list[str] = []
    in_section = False
    prev: str | None = None
    for i, line in enumerate(lines):
        if PRIVATE_HEADING_RE.search(line):
            in_section = True
            private_idx.add(i)
            prev = line
            continue
        if in_section and _is_heading(line, prev) and not re.fullmatch(r"\s*[-=_]{3,}\s*", line):
            in_section = False
        parsed = parse_private_line(line)
        if parsed and (in_section or PRIVATE_TOPIC_RE.search(line)):
            for key, value in parsed.items():
                answers.setdefault(key, value)
            private_idx.add(i)
        if in_section and line.strip():
            private_idx.add(i)
            if not re.fullmatch(r"\s*[-=_]{3,}\s*", line):
                notes.append(collapse(re.sub(r"^\s*[-*•]+\s*", "", line)))
        prev = line
    if notes:
        answers["notes"] = notes
    return answers, private_idx


def is_private_fact(fact: dict) -> bool:
    blob = " ".join(str(fact.get(k) or "") for k in ("text", "source_quote", "title"))
    return bool(PRIVATE_TOPIC_RE.search(blob))


# ----------------------------------------------------------------------------- biodata

_LABEL_SEP = r"\s*[:\-–]\s*"
BIODATA_LABELS = {
    "date_of_birth": r"date\s+of\s+birth|d\.?\s?o\.?\s?b\.?|birth\s*date|born\s+on",
    "parent_occupation": r"(?:father|mother|parent)'?s?\s+(?:occupation|profession|job|work)",
    "father_name": r"father'?s?\s+name|father",
    "mother_name": r"mother'?s?\s+name|mother",
    "age": r"age",
    "hometown": r"home\s?town|native(?:\s+place)?|place\s+of\s+birth|birth\s*place",
    "blood_group": r"blood\s+group",
    "spouse_name": r"(?:husband|wife|spouse)'?s?\s+name",
    "gender": r"gender|sex",
    "marital_status": r"marital\s+status",
    "religion": r"religion",
    "caste": r"caste|category",
    "nationality": r"nationality",
    "full_address": (
        r"(?:permanent|present|current|residential|postal|correspondence|home)?\s*address"
    ),
    "passport": r"passport\s+(?:no\.?|number)",
    "pan": r"pan\s+(?:no\.?|number|card)",
    "aadhaar": r"aadhaa?r(?:\s+(?:no\.?|number))?",
}
_ANY_LABEL = "|".join(f"(?:{p})" for p in BIODATA_LABELS.values())
# A label at the start of a line or after a column gap; its value runs to the next label or EOL.
BIODATA_FIELD_RE = re.compile(
    rf"(?i)(?:^|(?<=\s))(?P<label>{_ANY_LABEL}){_LABEL_SEP}(?P<value>.*?)"
    rf"(?=\s+(?:{_ANY_LABEL}){_LABEL_SEP}|$)",
    re.MULTILINE,
)
PHOTO_RE = re.compile(r"(?i)\[\s*photo\s*\]|^\s*photo\s*$", re.MULTILINE)
DECLARATION_RE = re.compile(r"(?i)\bi\s+hereby\s+declare\b")
HOMETOWN_RE = re.compile(r"(?i)\b(?:home\s?town|native\s+place)\b")
# Biodata written as prose in notes: "age 24, unmarried", "i am 24 years old".
INLINE_BIODATA_RE = re.compile(
    r"(?i)\bage\s*(?:is\s+|of\s+)?\d{2}\b|\b\d{2}\s*(?:years?|yrs?)\s+old\b|\b(?:un)?married\b|"
    r"\bbachelor\s+\(unmarried\)"
)
# An address that runs on: a PIN code, an Indian state, "near"/"opp", a "12," house number, or
# locality words.
_STATES = (
    r"andhra\s+pradesh|arunachal|assam|bihar|chhattisgarh|goa|gujarat|haryana|himachal|"
    r"jharkhand|karnataka|kerala|madhya\s+pradesh|maharashtra|manipur|meghalaya|mizoram|nagaland|"
    r"odisha|orissa|punjab|rajasthan|sikkim|tamil\s+nadu|telangana|tripura|uttar\s+pradesh|"
    r"uttarakhand|west\s+bengal|delhi"
)
ADDRESS_CONT_RE = re.compile(
    rf"(?i)(?<!\d)[1-9]\d{{2}}\s?\d{{3}}(?!\d)|\b(?:{_STATES})\b|\b(?:near|opp\.?|opposite|behind|"
    r"nagar|road|rd\.?|lane|street|colony|layout|sector|apartments?|enclave|society|taluka|"
    r"dist(?:rict)?\.?|village|post|cross|main|phase|block|floor|tower|residency|chowk|"
    r"galli|wadi|peth|bus\s+stand)\b|^\s*\d+[A-Za-z]?\s*,"
)

# A fact about any of these is biodata and is dropped.
BIODATA_FACT_RE = re.compile(
    r"(?i)(?:date\s+of\s+birth|\bd\.?o\.?b\b|\bborn\s+(?:on|in)\b|father'?s?\s+name|mother'?s?\s+name|"
    r"\bmarital\s+status\b|\bmarried\b|\bunmarried\b|\breligion\b|\bcaste\b|\bgender\s*:|\bsex\s*:|"
    r"\bnationality\b|(?:permanent|present|residential|postal|home)\s+address|\baddress\s*:|"
    r"\bhome\s?town\b|\bnative\s+place\b|\[photo\]|\bi\s+hereby\s+declare\b|"
    r"(?:father|mother|parent)'?s?\s+(?:occupation|profession)|\bage\s*[:\-–]?\s*\d{2}\b|"
    r"\b\d{2}\s*(?:years?|yrs?)\s+old\b|\bblood\s+group\b|"
    r"\bpassport\s+(?:no|number)\b|\baadhaa?r\b|\bpan\s+(?:no|number|card)\b)"
)


def _label_kind(label: str) -> str:
    for kind, pattern in BIODATA_LABELS.items():
        if re.fullmatch(rf"(?i){pattern}", label.strip()):
            return kind
    return "biodata"


def redact_biodata(text: str) -> tuple[str, list[str]]:
    """Replace biodata values with ``[redacted]``; return the new text and the kinds found.

    An address label and its value become one ``[redacted]`` (so no "Address:" label is left
    to look like an address). Lines after it are redacted too while they look like an address
    (a PIN code, a state, "near"/"opp", a house number, locality words) or the line before
    ended with a comma, up to 3 lines.
    """
    kinds: list[str] = []

    def note(kind: str) -> None:
        if kind not in kinds:
            kinds.append(kind)

    out_lines: list[str] = []
    address_lines = 0  # > 0 while an address may still be running on
    prev_comma = False
    for line in text.splitlines():
        if address_lines and line.strip() and (prev_comma or ADDRESS_CONT_RE.search(line)):
            prev_comma = line.rstrip().endswith(",")
            address_lines -= 1
            out_lines.append(BIODATA_MARK)
            continue
        address_lines = 0
        started_address = False

        def field(m: re.Match[str]) -> str:
            nonlocal started_address
            kind = _label_kind(m.group("label"))
            value = m.group("value")
            if not value.strip():
                return m.group(0)
            note(kind)
            if kind == "full_address":
                started_address = True
                return BIODATA_MARK
            return m.group(0)[: m.start("value") - m.start()] + BIODATA_MARK

        line = BIODATA_FIELD_RE.sub(field, line)
        if INLINE_BIODATA_RE.search(line):
            note("personal_details")
            line = INLINE_BIODATA_RE.sub(BIODATA_MARK, line)
        if PHOTO_RE.search(line):
            note("photo_placeholder")
            line = PHOTO_RE.sub(" ", line).strip() if line.strip().lower() != "photo" else ""
        if DECLARATION_RE.search(line):
            note("declaration")
        if HOMETOWN_RE.search(line):
            note("hometown")
        if started_address:
            address_lines = 3
            prev_comma = line.rstrip().endswith(",")
        out_lines.append(line)
    return "\n".join(out_lines), kinds


def is_biodata_fact(fact: dict) -> bool:
    blob = " ".join(str(fact.get(k) or "") for k in ("text", "source_quote", "title"))
    return bool(BIODATA_FACT_RE.search(blob))
