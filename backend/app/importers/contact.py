"""Contact block extraction and redaction, by code only.

Contact details never go to an AI provider. :func:`extract_contact` reads the email, phone,
LinkedIn/GitHub/portfolio links, name and city with regexes and line heuristics;
:func:`prepare_for_ai` then removes them (plus biodata and private form answers) and runs the
shared guard :func:`app.ai.redact.assert_no_contact_data` on the result. That cleaned text is
the only text an AI sees, and the only text stored as the source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.ai.redact import (
    OBFUSCATED_EMAIL_RE,
    REDACTED,
    SPELLED_EMAIL_RE,
    assert_no_contact_data,
    redact_contacts,
)
from app.domain import ContactInfo
from app.importers.private import (
    BIODATA_FIELD_RE,
    PRIVATE_MARK,
    find_cities,
    find_private,
    redact_biodata,
)
from app.importers.text import BASE_SKILLS, find_skills

EMAIL_RE = re.compile(
    r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
# Indian mobile: optional +91 / 91 / 0091 / 0, then 10 digits starting 6-9 (any 5+5 or 3+3+4 split).
IN_PHONE_RE = re.compile(r"(?<![\w+])(?:(?:\+|00)?91[\s-]*|0)?([6-9](?:[\s-]?\d){9})(?!\d)")
INTL_PHONE_RE = re.compile(r"(?<![\w+])\+(\d{1,3})[\s-]?(\d(?:[\s().-]?\d){6,13})(?!\d)")
LINKEDIN_RE = re.compile(r"(?i)(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([A-Za-z0-9_%-]+)/?")
GITHUB_RE = re.compile(
    r"(?i)(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))(?![\w-])/?"
)
OTHER_URL_RE = re.compile(
    r"(?i)\b(?:https?://|www\.)[^\s<>\"'()|]+|\b[\w-]+\.(?:github\.io|vercel\.app|netlify\.app|dev)\b[^\s|]*"
)

# "Twitter: @kavya_codes", "LeetCode - kavya_codes |": a handle after a social/coding label.
# Without an "@" the value must be one token that ends the field, so "LeetCode: solved 500
# problems" is left alone.
_SOCIAL_URLS = {
    "twitter": "https://x.com/{}",
    "x": "https://x.com/{}",
    "instagram": "https://instagram.com/{}",
    "insta": "https://instagram.com/{}",
    "leetcode": "https://leetcode.com/u/{}",
    "codeforces": "https://codeforces.com/profile/{}",
    "codechef": "https://www.codechef.com/users/{}",
    "hackerrank": "https://www.hackerrank.com/profile/{}",
    "kaggle": "https://www.kaggle.com/{}",
    "medium": "https://medium.com/@{}",
    "gitlab": "https://gitlab.com/{}",
    "github": "https://github.com/{}",
    "linkedin": "https://www.linkedin.com/in/{}",
}
SOCIAL_HANDLE_RE = re.compile(
    r"(?i)\b(?P<site>twitter|x(?=\s*\(twitter\))|instagram|insta|leetcode|codeforces|codechef|"
    r"hackerrank|kaggle|medium|telegram|discord|skype|gitlab|github|linkedin|"
    r"stack\s?overflow|behance|dribbble|hashnode|topmate)\b(?:\s*\(twitter\))?"
    r"(?:\s+(?:handle|id|profile|username|user))?"
    r"(?:\s*[:\-\u2013|=]\s*(?P<at>@)?|\s*(?P<at2>@))"
    r"(?P<v>(?=[A-Za-z0-9_.-]*[A-Za-z])[A-Za-z0-9_][A-Za-z0-9_.-]{1,38})"
)

_NOT_NAME = {
    "resume",
    "curriculum vitae",
    "cv",
    "bio data",
    "biodata",
    "bio-data",
    "photo",
    "profile",
    "personal details",
    "contact",
    "objective",
    "career objective",
}
_HEADING_WORDS = re.compile(
    r"(?i)\b(?:objective|summary|experience|education|skills|projects|profile|contact|details|"
    r"qualification|certifications?|achievements?|declaration|developer|engineer|manager|"
    r"intern|student|analyst|consultant|architect|lead|resume|vitae|biodata|portfolio)\b"
)
_NAME_TOKEN = re.compile(r"^(?:[A-Z][A-Za-z'-]*\.?|[A-Z]\.)$")
_HONORIFIC = re.compile(r"(?i)^(?:mr|mrs|ms|dr|shri|smt|sri|kum|miss)\.?$")
_NAME_LABEL_RE = re.compile(r"(?i)^\s*(?:full\s+|candidate'?s?\s+)?name\s*[:\-\u2013]\s*")
# A header line holds the name and other fields: "Kavya Iyer | Backend Developer",
# "KAVYA IYER - Software Engineer", "Kavya Iyer, Pune".
_FIELD_SPLIT_RE = re.compile(r"\s*(?:\||,|;|\u2022|\u00b7|\t|\s[-\u2013\u2014]\s)\s*")
# Words that put a line in the body, not the header: verbs, tools, address words.
_BODY_WORDS = {
    "built", "build", "developed", "develop", "worked", "work", "led", "managed", "designed",
    "implemented", "created", "wrote", "improved", "reduced", "using", "with", "for", "and",
    "the", "in", "at", "on", "of", "to", "apis", "api", "team", "project", "projects",
    "nagar", "road", "lane", "street", "colony", "layout", "sector", "apartments", "apartment",
    "enclave", "society", "near", "opp", "flat", "house", "district", "dist", "taluka",
    "village", "post", "cross", "main", "phase", "block", "floor", "tower", "residency",
}  # fmt: skip
_SKILL_WORDS = {s.lower() for s in BASE_SKILLS}
# Self-introductions in notes. Names are redacted, never stored. Read in the first 3 lines.
_NOTES_WORDS = r"(?:brain\s*dump|braindump|notes?|resume|cv|career|profile|draft|dump|ke\s+liye)"
_SELF_INTRO_RES = (
    # "hi, rahul here", "kavya here. 3 yrs exp", "hello! it's kavya here"
    re.compile(
        r"(?i)(?:^|\b(?:hi|hello|hey|namaste)\b[\s,!.-]*)(?:i'?m\s+|this\s+is\s+|it'?s\s+)?"
        r"([a-z]{3,20})\s+here\b"
    ),
    # "my name is kavya iyer", "myself kavya"
    re.compile(r"(?i)\b(?:my\s+name\s+is|myself|name\s*:)\s+([a-z]{3,20})(?:\s+([a-z]{3,20}))?\b"),
    # "I am Kavya Iyer", "I'm Kavya", "this is Kavya": capitalised names only
    re.compile(r"\b(?i:i\s+am|i'?m|this\s+is)\s+([A-Z][a-z]{2,19})(?:\s+([A-Z][a-z]{2,19}))?\b"),
    # "meera - braindump for new CV" (a notes word must follow)
    re.compile(rf"(?i)^\s*([a-z]{{3,20}})\s*[-:\u2013]\s*.*\b{_NOTES_WORDS}\b"),
    # "resume ke liye notes - ananya" (a notes word must come before)
    re.compile(rf"(?i)\b{_NOTES_WORDS}\b.*[-\u2013]\s*([a-z]{{3,20}})\s*$"),
)
_NOT_A_NAME = {
    "notes", "note", "resume", "braindump", "brain", "dump", "draft", "todo", "update",
    "career", "profile", "summary", "backend", "frontend", "fullstack", "experience", "work",
    "projects", "skills", "jobs", "job", "here", "the", "and", "for", "new", "old", "list",
    "random", "stuff", "basics", "basic", "payments", "about", "working", "currently", "also",
    "not", "just", "still", "now", "back", "going", "trying", "looking", "done", "fine",
    "senior", "junior", "fresher", "developer", "engineer", "manager", "student", "intern",
    "final", "year", "from", "with", "into", "available", "open", "happy", "sorry", "typing",
    "writing", "dumping", "ok", "okay", "so", "well",
}  # fmt: skip
_CITY_LABEL_RE = re.compile(
    r"(?i)\b(?:current\s+)?(?:location|city|based\s+in)\s*[:\-–]\s*([A-Za-z .]+)"
)


@dataclass
class ContactScan:
    """What :func:`extract_contact` found: the contact, plus raw strings to redact."""

    contact: ContactInfo | None
    raw_values: list[str] = field(default_factory=list)


def _format_phone(national: str) -> str:
    return f"+91 {national[:5]} {national[5:]}"


def _clean_name_line(line: str) -> str:
    line = re.sub(r"(?i)\[\s*photo\s*\]", " ", line)
    return re.sub(r"\s+", " ", line).strip(" |,-")


def _looks_like_name(segment: str) -> bool:
    """2-5 capitalised name words, with no heading word, verb, tool, city or address word."""
    if not segment or segment.lower() in _NOT_NAME or _HEADING_WORDS.search(segment):
        return False
    if any(ch.isdigit() for ch in segment) or "@" in segment or "/" in segment:
        return False
    tokens = [t for t in segment.split() if not _HONORIFIC.match(t)]
    if not 2 <= len(tokens) <= 5 or not all(_NAME_TOKEN.match(t) for t in tokens):
        return False
    lowered = {t.lower().strip(".") for t in tokens}
    if lowered & _BODY_WORDS or lowered & _SKILL_WORDS or find_skills(segment):
        return False
    return not find_cities(segment)


def _father_tokens(text: str) -> set[str]:
    m = re.search(r"(?im)^\s*father'?s?\s+name\s*[:\-–]\s*(.+)$", text)
    if not m:
        return set()
    tokens = [t for t in re.split(r"\s+", m.group(1).strip()) if t and not _HONORIFIC.match(t)]
    return {tokens[0].lower().strip(".")} if tokens else set()


def _first_contact_at(line: str) -> int | None:
    """Where the first email, phone or link in ``line`` starts, if any."""
    starts = [
        m.start()
        for pattern in (EMAIL_RE, IN_PHONE_RE, INTL_PHONE_RE, LINKEDIN_RE, GITHUB_RE, OTHER_URL_RE)
        for m in [pattern.search(line)]
        if m
    ]
    label = re.search(
        r"(?i)\b(?:e-?mail|mob(?:ile)?|ph(?:one)?|contact|tel)\b\s*(?:no\.?)?\s*[:\-]", line
    )
    if label:
        starts.append(label.start())
    return min(starts) if starts else None


def _header_lines(text: str) -> list[str]:
    """The lines before (and the start of the line holding) the first email/phone/link.

    The name is read only here: a line below the contact block is body text. Without any
    contact item, only the top 3 lines count.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head: list[str] = []
    for line in lines[:10]:
        at = _first_contact_at(line)
        if at is not None:
            head.append(line[:at])
            return head
        head.append(line)
    return lines[:3]


def _name_from(text: str) -> tuple[str | None, str | None]:
    """(clean name, raw segment) from the document header, or (None, None) if not confident."""
    father = _father_tokens(text)
    for raw in _header_lines(text):
        line = _clean_name_line(raw)
        label = _NAME_LABEL_RE.match(line)
        if label:
            line = line[label.end() :]
        for segment in _FIELD_SPLIT_RE.split(line):
            segment = segment.strip(" .:-")
            if not _looks_like_name(segment):
                continue
            tokens = [t for t in segment.split() if not _HONORIFIC.match(t)]
            # A father's first name used as a middle name is biodata, not the display name.
            if len(tokens) > 2 and father:
                tokens = (
                    [tokens[0]]
                    + [t for t in tokens[1:-1] if t.lower() not in father]
                    + [tokens[-1]]
                )
            name = " ".join(t if not t.isupper() or len(t) <= 2 else t.capitalize() for t in tokens)
            return name, segment
    return None, None


def _city_from(text: str) -> str | None:
    for m in _CITY_LABEL_RE.finditer(text):
        cities = find_cities(m.group(1))
        if cities:
            return cities[0]
    head = "\n".join(text.splitlines()[:6])
    head_wo_address = BIODATA_FIELD_RE.sub(" ", head)
    cities = find_cities(head_wo_address)
    if cities:
        return cities[0]
    m = re.search(r"(?im)^\s*(?:\w+\s+)?address\s*[:\-–]\s*(.+)$", text)
    if m:
        cities = find_cities(m.group(1))
        if cities:
            return cities[-1]
    return None


def self_intro_names(text: str) -> list[str]:
    """Names a note's author gives in its first 3 non-empty lines (to redact, never to store)."""
    head = [ln for ln in text.splitlines() if ln.strip()][:3]
    found: list[str] = []
    for line in head:
        for pattern in _SELF_INTRO_RES:
            for m in pattern.finditer(line):
                for token in m.groups():
                    low = (token or "").lower()
                    if (
                        low
                        and low not in _NOT_A_NAME
                        and low not in _SKILL_WORDS
                        and not _HEADING_WORDS.search(low)
                        and low not in found
                    ):
                        found.append(low)
    return found


def extract_contact(text: str, *, with_name: bool = True) -> ContactScan:
    """Find the candidate's contact block in a resume or notes, by code.

    ``with_name`` is False for notes (the first line of a braindump is not a name header).
    """
    raw: list[str] = []
    email = None
    m = EMAIL_RE.search(text)
    if m:
        email = m.group(0)
    for em in EMAIL_RE.finditer(text):
        raw.append(em.group(0))
    # "kavya [at] example [dot] com", "kavya at example dot com"
    for pattern in (OBFUSCATED_EMAIL_RE, SPELLED_EMAIL_RE):
        for om in pattern.finditer(text):
            raw.append(om.group(0))
            if email is None:
                decoded = re.sub(
                    r"(?i)\s*[\[({<]?\s*\bat\b\s*[\])}>]?\s*", "@", om.group(0), count=1
                )
                decoded = re.sub(r"(?i)\s*[\[({<]?\s*\bdot\b\s*[\])}>]?\s*", ".", decoded)
                if EMAIL_RE.fullmatch(decoded):
                    email = decoded

    phone = None
    for pm in IN_PHONE_RE.finditer(text):
        national = re.sub(r"\D", "", pm.group(1))
        raw.append(pm.group(0))
        if phone is None:
            phone = _format_phone(national)
    if phone is None:
        im = INTL_PHONE_RE.search(text)
        if im:
            phone = f"+{im.group(1)} {re.sub(r'[^0-9]', '', im.group(2))}"
            raw.append(im.group(0))

    links: list[str] = []
    for lm in LINKEDIN_RE.finditer(text):
        url = f"https://www.linkedin.com/in/{lm.group(1)}"
        raw.append(lm.group(0))
        if url not in links:
            links.append(url)
    for gm in GITHUB_RE.finditer(text):
        url = f"https://github.com/{gm.group(1)}"
        raw.append(gm.group(0))
        if url not in links:
            links.append(url)
    for om in OTHER_URL_RE.finditer(text):
        url = om.group(0).rstrip(".,;")
        if "linkedin.com" in url.lower() or "github.com" in url.lower():
            continue
        raw.append(url)
        if url not in links and not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        if url not in links:
            links.append(url)
    for sm in SOCIAL_HANDLE_RE.finditer(text):
        handle = sm.group("v").rstrip(".-")
        if not (sm.group("at") or sm.group("at2")):
            rest = text[sm.end() :]
            if not re.match(r"[ \t]*(?:$|\n|[|,;])", rest):
                continue  # "LeetCode: solved 500 problems" is not a handle
        raw.append(("@" if sm.group("at") or sm.group("at2") else "") + handle)
        raw.append(handle)
        template = _SOCIAL_URLS.get(sm.group("site").lower())
        if template:
            url = template.format(handle)
            if url not in links:
                links.append(url)

    name = raw_name = None
    if with_name:
        name, raw_name = _name_from(text)
        if raw_name:
            raw.append(raw_name)
    city = _city_from(text) if with_name else None

    if not any((name, email, phone, links, city)):
        return ContactScan(None, raw)
    return ContactScan(
        ContactInfo(name=name, email=email, phone=phone, city=city, links=tuple(links)), raw
    )


def _redact_raw(text: str, values: list[str]) -> str:
    """Replace each found value (word-bounded when it starts or ends with a letter or digit)."""
    for value in sorted({v for v in values if v and len(v.strip()) >= 3}, key=len, reverse=True):
        lead = r"(?<![A-Za-z0-9])" if value[0].isalnum() else ""
        tail = r"(?![A-Za-z0-9])" if value[-1].isalnum() else ""
        text = re.sub(lead + re.escape(value) + tail, REDACTED, text, flags=re.IGNORECASE)
    return text


@dataclass
class Prepared:
    """Text that is safe to store and to send to an AI provider, and what was taken out.

    ``name_known`` is False when neither the text's header nor the caller's stored contact
    gives the candidate's name. The name cannot then be removed reliably, so the caller must
    not send the text to an AI provider.
    """

    text: str
    contact: ContactInfo | None
    private_answers: dict
    biodata: list[str]
    name_known: bool = True


def _combine(found: ContactInfo | None, known: ContactInfo | None) -> ContactInfo | None:
    if known is None:
        return found
    if found is None:
        return known
    return ContactInfo(
        name=known.name or found.name,
        email=known.email or found.email,
        phone=known.phone or found.phone,
        city=known.city or found.city,
        links=tuple(dict.fromkeys((*known.links, *found.links))),
    )


def _redact_word(text: str, word: str) -> str:
    return re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", REDACTED, text)


def _email_name_tokens(email: str | None) -> list[str]:
    """Name-like parts of an email's local part ("kavya.iyer92" -> kavya, iyer)."""
    if not email or "@" not in email:
        return []
    local = email.split("@", 1)[0]
    return [t for t in re.split(r"[^A-Za-z]+", local) if len(t) >= 3]


def prepare_for_ai(
    text: str, *, with_name: bool = True, known: ContactInfo | None = None
) -> Prepared:
    """Extract and remove contact data, biodata and private form answers from ``text``.

    ``known`` is the candidate's stored contact, if the caller has it: its values are removed
    too. Notes (``with_name=False``) have no name header, so their name is known only from
    ``known``. ``Prepared.contact`` is what *this* text states, not ``known``.
    Raises :class:`app.ai.redact.ContactDataLeak` if contact data would still remain.
    """
    scan = extract_contact(text, with_name=with_name)
    guard = _combine(scan.contact, known)
    name_known = bool(guard and guard.name)
    answers, private_idx = find_private(text)
    lines = text.splitlines()
    kept = [PRIVATE_MARK if i in private_idx else line for i, line in enumerate(lines)]
    out = "\n".join(kept)
    out, biodata = redact_biodata(out)
    out = _redact_raw(out, scan.raw_values)
    if not with_name:
        for token in self_intro_names(text):
            out = _redact_word(out, token)
    if not name_known:
        # No name to remove by value: at least remove the name-like parts of the email.
        for token in _email_name_tokens(guard.email if guard else None):
            out = _redact_word(out, token)
    out = redact_contacts(out, guard)
    assert_no_contact_data(out, guard)
    return Prepared(
        text=out,
        contact=scan.contact,
        private_answers=answers,
        biodata=biodata,
        name_known=name_known,
    )
