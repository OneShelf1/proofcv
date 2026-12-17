"""Contact-data redaction for every AI call (and for API responses without ``contact:read``).

Two layers do the redacting:

1. The candidate's **known** contact values: the full name (any order, any case, joined by
   spaces, dots, underscores, hyphens or nothing), each name part on its own in its written,
   capitalised, ALL-CAPS (4+ letters) or lowercase (5+ letters) form, the email and its local
   part, the phone in any spacing, every link and the username in it.
2. **Patterns** catch contact data the record does not hold: email addresses (also
   ``name [at] host [dot] com`` and ``name @ host.com``), Indian and international phone
   numbers (spaces, dots, slashes or hyphens between digits), ``http(s)://`` and ``www.`` URLs,
   bare profile and portfolio URLs, a bare domain after "Portfolio:" / "Website:" / "Blog:",
   a bare personal host with a path (``ravi.in/projects``), ``in/<handle>`` after "LinkedIn",
   PIN codes after a city or "PIN", and address lines.

Everything found becomes ``[redacted]``.

:func:`assert_no_contact_data` is the guard run on the final outgoing text. Besides re-running
the detectors it does an **independent** check of the known values with plain, normalised
matching (case folded; separators between name parts and between phone digits ignored), so a
form the redactor's patterns missed still stops the call. It raises :class:`ContactDataLeak`
naming only the *kinds* found, never the values.

Deliberate limits:

- The city is not redacted: it is a location, not a way to reach the candidate, and it appears
  in college names and job descriptions the AI needs.
- A single name part that is also a common word (Dev, Ram, Ray, Mark, Grace, ...) is only
  redacted next to another name part, so "16 GB RAM", "Dev team" and "ray tracing" survive.
  Lowercase parts under 5 letters and 3-letter ALL-CAPS parts are left alone for the same
  reason. The full name is always redacted.
- Fixture fact ids (``<slug>-fNN`` such as ``dev4y_rahul-f01``) are left intact; real fact ids
  are UUIDs.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from app.domain import ContactInfo

REDACTED = "[redacted]"

# Letter/digit boundaries: "_", "-", "." and the like count as separators, so "Rahul_Menon"
# and "rahul-dev" are caught.
_B = r"(?<![A-Za-z0-9])"
_A = r"(?![A-Za-z0-9])"

# Characters that end a URL. Quotes and backslashes are included so redacting inside a JSON
# document never breaks its string syntax.
_URL_BODY = r"[^\s<>\"'\\()\[\]{}|^`,]"
_URL_TRAILING = ".,;:!?"

EMAIL_RE = re.compile(
    r"(?<![\w.%+-])[A-Za-z0-9._%+-]+[ \t]?@[ \t]?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
_OBF_DOT = r"(?:\s*[\[({<]\s*dot\s*[\])}>]\s*|\s+dot\s+|\.)"
# rahul.menon[at]example[dot]com, rahul (at) example.com, rahul {at} example {dot} in
OBFUSCATED_EMAIL_RE = re.compile(
    rf"(?i)(?<![\w.%+-])[a-z0-9._%+-]+\s*[\[({{<]\s*at\s*[\])}}>]\s*"
    rf"[a-z0-9-]+(?:{_OBF_DOT}[a-z0-9-]+)*{_OBF_DOT}[a-z]{{2,}}{_A}"
)
# rahul at example dot com (both words spelled out, so "worked at Infosys" is left alone)
SPELLED_EMAIL_RE = re.compile(
    rf"(?i)(?<![\w.%+-])[a-z0-9._%+-]+\s+at\s+[a-z0-9-]+(?:\s+dot\s+[a-z0-9-]+)+{_A}"
)

_PHONE_SEP = r"[\s./-]"
# +<country code> then 7-14 more digits with common separators; digit count checked in code.
INTL_PHONE_RE = re.compile(r"(?<![\w+])\+\d[\d\s()./-]{6,22}\d(?!\d)")
# 10-digit Indian mobile, with optional 91 / 0091 / +91 / 0 prefix and any spacing.
IN_MOBILE_RE = re.compile(
    rf"(?<![\w+])(?:(?:\+|00)?91{_PHONE_SEP}?)?0?[6-9](?:{_PHONE_SEP}?\d){{9}}(?!\d)"
)
# Indian landline: STD code with a leading 0, a separator, then the subscriber number.
IN_LANDLINE_RE = re.compile(r"(?<![\w+])0\d{2,4}[\s./-]\d{6,8}(?!\d)")

URL_RE = re.compile(rf"(?i)\b(?:https?://|www\.){_URL_BODY}+")

_PROFILE_HOSTS = (
    r"linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|twitter\.com|x\.com|medium\.com|"
    r"behance\.net|dribbble\.com|stackoverflow\.com|leetcode\.com|hackerrank\.com|"
    r"codechef\.com|codeforces\.com|kaggle\.com|instagram\.com|facebook\.com|dev\.to|"
    r"hashnode\.dev|topmate\.io|wa\.me"
)
_PORTFOLIO_SUFFIXES = (
    r"github\.io|gitlab\.io|vercel\.app|netlify\.app|pages\.dev|herokuapp\.com|"
    r"wordpress\.com|blogspot\.com|substack\.com|notion\.site|carrd\.co|hashnode\.dev|"
    r"web\.app|firebaseapp\.com|framer\.website|wixsite\.com"
)
PROFILE_URL_RE = re.compile(
    rf"(?i)(?<![\w.@/-])(?:[a-z]{{2,3}}\.)?(?:{_PROFILE_HOSTS})(?:/{_URL_BODY}*)?"
)
PORTFOLIO_URL_RE = re.compile(
    rf"(?i)(?<![\w.@/-])[\w-]+(?:\.[\w-]+)*\.(?:{_PORTFOLIO_SUFFIXES})(?:/{_URL_BODY}*)?"
)

# Top-level domains people use for personal sites.
_PERSONAL_TLDS = (
    r"co\.in|dev|me|in|io|com|co|tech|site|xyz|app|page|online|blog|ai|codes|space|"
    r"website|org|live|info|pro|cv|bio|link|one|net"
)
_PATH_TLDS = _PERSONAL_TLDS.replace("|net", "")  # "ASP.NET/C#" is a skill, not a site
# "Portfolio: ravikumar.dev", "Website - ravi.in", "Blog: ravi.hashnode.dev/posts"
LABELLED_SITE_RE = re.compile(
    rf"(?i)\b(?:portfolio|website|web\s?site|personal\s+(?:site|page)|blog|homepage|"
    rf"home\s?page|site)\b\s*(?:[:|=>\u2013\u2014-]+|\bis\b)?\s*"
    rf"(?P<v>(?:[a-z0-9-]+\.)+(?:{_PERSONAL_TLDS}){_A}(?:/{_URL_BODY}*)?)"
)
# A bare personal host with a path: "ravi.in/projects", "ravikumar.dev/blog". The first label
# needs 2+ characters so "B.Tech/M.Tech" is left alone, and the path must start lowercase.
PATH_SITE_RE = re.compile(
    rf"(?<![\w.@/-])(?:[A-Za-z0-9-]{{2,}}\.)+(?i:{_PATH_TLDS}){_A}/[a-z0-9_~@%-]{_URL_BODY}*"
)
_TECH_HOSTS = frozenset({"socket.io", "deno.land", "pkg.go.dev", "npmjs.com", "pypi.org"})
# "LinkedIn - in/ravi-kumar-123", "LinkedIn: in/ravi"
LINKEDIN_HANDLE_RE = re.compile(
    r"(?i)\blinked\s?in\b[^A-Za-z0-9\n]{0,6}(?:profile[^A-Za-z0-9\n]{0,4})?"
    r"(?P<v>(?:in|pub)/[A-Za-z0-9_%-]+/?)"
)

_PIN = r"(?P<v>[1-9]\d{2}\s?\d{3})(?!\d)"
PIN_LABEL_RE = re.compile(
    rf"(?i)\b(?:pin\s*code|pincode|pin|postal\s+code|zip\s*code|zip)\b\s*(?:no\.?)?\s*"
    rf"[:#.=-]?\s*{_PIN}"
)
_CITIES = (
    r"Bengaluru|Bangalore|Mumbai|Navi Mumbai|Thane|New Delhi|Delhi|Chennai|Hyderabad|"
    r"Secunderabad|Pune|Kolkata|Ahmedabad|Noida|Greater Noida|Gurugram|Gurgaon|Ghaziabad|"
    r"Faridabad|Jaipur|Kochi|Cochin|Thiruvananthapuram|Trivandrum|Coimbatore|Chandigarh|"
    r"Mohali|Indore|Lucknow|Nagpur|Mysuru|Mysore|Bhubaneswar|Visakhapatnam|Vizag|Vadodara|"
    r"Surat|Bhopal|Patna|Mangaluru|Mangalore|Madurai|Nashik|Kanpur|Ranchi|Guwahati|Dehradun"
)
PIN_AFTER_CITY_RE = re.compile(rf"(?i)\b(?:{_CITIES})\b[\s,\u2013-]{{1,3}}{_PIN}")
# "Address: 12, 4th Cross, HSR Layout" and "Flat No. 12, Lake View Apartments, ..." (the
# rest of the line goes too).
ADDRESS_LINE_RE = re.compile(
    r"(?im)\b(?:(?:permanent|current|residential|home|postal|mailing)\s+)?address\b"
    r"(?:\s*:|\s+[\u2013-])\s*(?P<v>(?!\[redacted\])\S[^\n]{3,})"
)
STREET_RE = re.compile(
    r"(?im)\b(?:flat|house|door|plot|apartment|apt|h)\.?\s*(?:no\.?|number|#)\s*[:.-]?\s*"
    r"[A-Za-z0-9/-]*\d[^\n]*"
)

_PORTFOLIO_SUFFIX_RE = re.compile(rf"(?i)^([\w-]+)\.(?:{_PORTFOLIO_SUFFIXES})$")
_GENERIC_PATH_SEGMENTS = frozenset(
    {"in", "pub", "profile", "profiles", "u", "user", "users", "company", "people", "about"}
)
_MIN_TOKEN = 3

# Fixture fact ids ("<slug>-fNN") are kept intact; real fact ids are UUIDs.
_FACT_ID_RE = re.compile(r"(?<![A-Za-z0-9_-])[a-z0-9]+(?:_[a-z0-9]+)+-f\d{2,}(?![A-Za-z0-9_-])")

# Email local parts that are ordinary words; redacting them would damage normal text.
_COMMON_LOCALS = frozenset(
    {
        "hello", "hi", "hey", "info", "contact", "contactme", "mail", "email", "me", "work",
        "admin", "jobs", "job", "careers", "career", "hr", "hire", "hireme", "support",
        "office", "team", "dev", "code", "resume", "cv", "personal", "inbox", "connect",
        "reach", "talk", "letstalk", "enquiry", "enquiries", "query", "sales", "webmaster",
        "noreply", "no-reply", "test", "user", "home", "hola", "namaste", "mailbox",
    }
)  # fmt: skip
# Name parts (and handles) that are also common words or tech terms: only redacted as part of
# the full name.
_COMMON_WORDS = frozenset(
    {
        "dev", "ram", "ray", "mark", "will", "rose", "hope", "ruby", "jade", "grace", "faith",
        "frank", "sunny", "rich", "bill", "art", "may", "june", "april", "august", "summer",
        "crystal", "pearl", "java", "rust", "swift", "kotlin", "scala", "joy", "sky", "star",
        "king", "rock", "hunter", "page", "chase", "angel", "honey", "gold", "amber", "ivy",
        "lily", "iris", "daisy", "dawn", "eve", "glory", "prince", "dart", "julia", "elm",
        "max", "ace", "neo", "nova", "sage", "early", "young", "white", "black", "brown",
        "green", "long", "short", "little", "noble", "rice", "bell", "ford", "cook", "baker",
        "hall", "wood", "stone", "field", "light", "hill", "lake", "river", "devops", "web",
        "data", "cloud", "admin", "user", "test",
    }
)  # fmt: skip


class ContactDataLeak(RuntimeError):  # noqa: N818 - reads as "a leak was found"
    """Contact data is still present in text about to leave the system.

    The message names the kinds found (``email``, ``phone``, ...), never the values.
    """

    def __init__(self, kinds: list[str]):
        self.kinds = kinds
        super().__init__("contact data found in outgoing text: " + ", ".join(kinds))


@dataclass(frozen=True)
class _Detector:
    kind: str
    pattern: re.Pattern[str]
    accept: Callable[[re.Match[str]], bool] | None = None


def _phone_digits_ok(match: re.Match[str]) -> bool:
    return 8 <= sum(ch.isdigit() for ch in match.group(0)) <= 15


def _not_tech_host(match: re.Match[str]) -> bool:
    host = match.group(0).split("/", 1)[0].lower()
    return host not in _TECH_HOSTS


def _word(token: str) -> str:
    """Regex for ``token`` between letter/digit boundaries (``_`` and ``-`` separate words)."""
    return rf"{_B}{re.escape(token)}{_A}"


def _flexible_digits(digits: str) -> str:
    return r"[\s()./-]*".join(re.escape(d) for d in digits)


def _link_parts(link: str) -> tuple[str | None, list[str]]:
    """(host+path without scheme/www/trailing slash, usernames in it) for one stored link."""
    raw = link.strip()
    if not raw:
        return None, []
    parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/")
    bare = f"{host}{path}" if host else None
    handles: list[str] = []
    for segment in path.split("/"):
        segment = segment.lstrip("@")
        if len(segment) >= _MIN_TOKEN and segment.lower() not in _GENERIC_PATH_SEGMENTS:
            handles.append(segment)
            break  # the first meaningful segment is the username (github.com/<user>/<repo>)
    portfolio = _PORTFOLIO_SUFFIX_RE.match(host)
    if portfolio and len(portfolio.group(1)) >= _MIN_TOKEN:
        handles.append(portfolio.group(1))
    return bare, handles


def _name_parts(name: str | None) -> list[str]:
    if not name:
        return []
    return [p.strip(".") for p in re.split(r"[\s,]+", name.strip()) if p.strip(".")]


def _name_orders(parts: list[str]) -> list[list[str]]:
    orders = [parts, list(reversed(parts))]
    if len(parts) > 2:  # first + last without the middle name, and each adjacent pair
        pairs = [(parts[0], parts[-1])] + list(zip(parts, parts[1:], strict=False))
        for x, y in pairs:
            orders += [[x, y], [y, x]]
    unique: list[list[str]] = []
    for order in orders:
        if order not in unique:
            unique.append(order)
    return unique


def _single_part_forms(part: str) -> list[str]:
    """Case forms of one name part that are safe to redact on their own (may be empty)."""
    letters = re.sub(r"[^A-Za-z]", "", part)
    if len(part) < _MIN_TOKEN or part.lower() in _COMMON_WORDS:
        return []
    forms = {part, part[:1].upper() + part[1:].lower()}
    if len(letters) >= 4:
        forms.add(part.upper())
    if len(letters) >= 5:
        forms.add(part.lower())
    return sorted(forms, key=len, reverse=True)


@lru_cache(maxsize=32)
def _known_detectors(contact: ContactInfo | None) -> tuple[_Detector, ...]:
    if contact is None:
        return ()
    found: list[_Detector] = []

    for link in contact.links:
        bare, handles = _link_parts(link)
        if bare:
            body = re.escape(bare)
            found.append(
                _Detector(
                    "link",
                    re.compile(rf"(?i)(?:https?://)?(?:www\.)?{body}/?(?![\w-])"),
                )
            )
        for handle in handles:
            if handle.lower() not in _COMMON_WORDS:
                found.append(_Detector("link_username", re.compile(rf"(?i){_word(handle)}")))

    if contact.email and contact.email.strip():
        email = contact.email.strip()
        found.append(_Detector("email", re.compile(rf"(?i){re.escape(email)}")))
        local = email.split("@", 1)[0]
        if len(local) >= _MIN_TOKEN + 1 and local.lower() not in _COMMON_LOCALS:
            found.append(_Detector("email", re.compile(rf"(?i){_word(local)}")))

    if contact.phone:
        digits = re.sub(r"\D", "", contact.phone)
        national = digits[-10:] if len(digits) > 10 else digits
        if len(national) >= 6:
            prefix = r"(?:(?:\+|00)?\d{1,3}[\s()./-]*)?"
            found.append(
                _Detector(
                    "phone",
                    re.compile(rf"(?<![\d+]){prefix}{_flexible_digits(national)}(?!\d)"),
                )
            )

    if contact.city and contact.city.strip():
        city = re.escape(contact.city.strip())
        found.append(_Detector("address", re.compile(rf"(?i){_B}{city}[\s,\u2013-]{{1,3}}{_PIN}")))

    parts = _name_parts(contact.name)
    if len(parts) >= 2:
        # The full name in any order and case, joined by up to 3 separators or by nothing.
        joined = "|".join(
            r"[^A-Za-z0-9\n]{0,3}".join(re.escape(p) for p in order)
            for order in _name_orders(parts)
        )
        found.append(_Detector("name", re.compile(rf"(?i){_B}(?:{joined}){_A}")))
    for part in parts:
        forms = _single_part_forms(part)
        if forms:
            alternatives = "|".join(re.escape(f) for f in forms)
            found.append(_Detector("name", re.compile(rf"{_B}(?:{alternatives}){_A}")))

    return tuple(found)


_PATTERN_DETECTORS: tuple[_Detector, ...] = (
    _Detector("url", URL_RE),
    _Detector("profile_url", PROFILE_URL_RE),
    _Detector("profile_url", PORTFOLIO_URL_RE),
    _Detector("profile_url", LINKEDIN_HANDLE_RE),
    _Detector("email", EMAIL_RE),
    _Detector("email", OBFUSCATED_EMAIL_RE),
    _Detector("email", SPELLED_EMAIL_RE),
    _Detector("profile_url", LABELLED_SITE_RE),
    _Detector("profile_url", PATH_SITE_RE, _not_tech_host),
    _Detector("address", ADDRESS_LINE_RE),
    _Detector("address", STREET_RE),
    _Detector("address", PIN_LABEL_RE),
    _Detector("address", PIN_AFTER_CITY_RE),
    _Detector("phone", INTL_PHONE_RE, _phone_digits_ok),
    _Detector("phone", IN_MOBILE_RE),
    _Detector("phone", IN_LANDLINE_RE),
)


def _detectors(contact: ContactInfo | None) -> tuple[_Detector, ...]:
    # Known links first (they contain handles and names), then generic URLs and emails
    # (which contain names), then phones, then bare names and handles.
    known = _known_detectors(contact)
    links = tuple(d for d in known if d.kind == "link")
    rest = tuple(d for d in known if d.kind != "link")
    return links + _PATTERN_DETECTORS + rest


def _replacement(detector: _Detector, value: str) -> str:
    if detector.kind in {"url", "profile_url"}:
        stripped = value.rstrip(_URL_TRAILING)
        return REDACTED + value[len(stripped) :]
    return REDACTED


def _substitute(detector: _Detector, text: str) -> str:
    has_value_group = "v" in detector.pattern.groupindex

    def replace(match: re.Match[str]) -> str:
        whole = match.group(0)
        if detector.accept is not None and not detector.accept(match):
            return whole
        if has_value_group and match.group("v") is not None:
            # Keep the label ("Portfolio:", "LinkedIn -", "Pune") and redact only the value.
            offset = match.start()
            start, end = match.span("v")
            inner = _replacement(detector, match.group("v"))
            return whole[: start - offset] + inner + whole[end - offset :]
        return _replacement(detector, whole)

    return detector.pattern.sub(replace, text)


def _protect_ids(text: str) -> tuple[str, list[str]]:
    ids: list[str] = []

    def stash(match: re.Match[str]) -> str:
        ids.append(match.group(0))
        return f"\ue000{chr(0xE100 + len(ids) - 1)}\ue000"

    if len(_FACT_ID_RE.findall(text)) > 0xF00:  # far beyond any real prompt: no masking
        return text, []
    return _FACT_ID_RE.sub(stash, text), ids


def _restore_ids(text: str, ids: list[str]) -> str:
    if not ids:
        return text
    return re.sub("\ue000(.)\ue000", lambda m: ids[ord(m.group(1)) - 0xE100], text)


def redact_contacts(text: str, contact: ContactInfo | None) -> str:
    """Replace every known contact value and every contact-like pattern with ``[redacted]``."""
    if not text:
        return text
    text, ids = _protect_ids(text)
    for detector in _detectors(contact):
        text = _substitute(detector, text)
    return _restore_ids(text, ids)


def find_contact_data(text: str, contact: ContactInfo | None) -> list[str]:
    """Kinds of contact data the redaction detectors still find in ``text`` (no values)."""
    if not text:
        return []
    text, _ids = _protect_ids(text)
    kinds: set[str] = set()
    for detector in _detectors(contact):
        for match in detector.pattern.finditer(text):
            if detector.accept is not None and not detector.accept(match):
                continue
            kinds.add(detector.kind)
            break
    return sorted(kinds)


# -- the independent guard ---------------------------------------------------------------------


def _loose(chunks: list[str]) -> re.Pattern[str]:
    """Lower-case chunks in order, anything but letters/digits between them, word-bounded."""
    body = r"[^a-z0-9]*".join(re.escape(c) for c in chunks)
    return re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])")


def _chunks(value: str) -> list[str]:
    return [c for c in re.split(r"[^a-z0-9]+", value.lower()) if c]


@lru_cache(maxsize=32)
def _guard_checks(contact: ContactInfo | None) -> tuple[tuple[str, Any], ...]:
    """(kind, check) pairs: a substring (str) or a pattern, both matched on lower-cased text."""
    if contact is None:
        return ()
    checks: list[tuple[str, Any]] = []
    parts = [p.lower() for p in _name_parts(contact.name)]
    if len(parts) >= 2:
        for order in _name_orders(parts):
            checks.append(("name", _loose([c for p in order for c in _chunks(p)])))
    elif parts and len(parts[0]) >= 5 and parts[0] not in _COMMON_WORDS:
        checks.append(("name", _loose(_chunks(parts[0]))))
    if contact.email and contact.email.strip():
        email = contact.email.strip().lower()
        checks.append(("email", email))
        local = email.split("@", 1)[0]
        local_chunks = _chunks(local)
        if sum(map(len, local_chunks)) >= 5 and local not in _COMMON_LOCALS:
            checks.append(("email", _loose(local_chunks)))
    if contact.phone:
        digits = re.sub(r"\D", "", contact.phone)
        national = digits[-10:] if len(digits) > 10 else digits
        if len(national) >= 8:
            checks.append(("phone_digits", national))
    for link in contact.links:
        bare, handles = _link_parts(link)
        if bare:
            checks.append(("link", bare.lower()))
        for handle in handles:
            handle_chunks = _chunks(handle)
            if sum(map(len, handle_chunks)) >= 5 and handle.lower() not in _COMMON_WORDS:
                checks.append(("link_username", _loose(handle_chunks)))
    return tuple(checks)


def _known_value_leaks(text: str, contact: ContactInfo | None) -> set[str]:
    checks = _guard_checks(contact)
    if not checks or not text:
        return set()
    lowered = text.lower()
    squashed = re.sub(r"\s+", "", lowered)
    # Digits with up to 3 separator characters between them are joined: "98765 . 43210".
    digit_run = re.sub(r"(?<=\d)[^a-z0-9\n]{1,3}(?=\d)", "", lowered)
    kinds: set[str] = set()
    for kind, check in checks:
        if kind == "phone_digits":
            if check in digit_run:
                kinds.add("phone")
        elif isinstance(check, str):
            if check in lowered or check in squashed:
                kinds.add(kind)
        elif check.search(lowered):
            kinds.add(kind)
    return kinds


def assert_no_contact_data(text: str, contact: ContactInfo | None) -> None:
    """Raise :class:`ContactDataLeak` if ``text`` still holds any contact data.

    Runs the redaction detectors and, independently of them, a normalised search for every
    known contact value.
    """
    kinds = set(find_contact_data(text, contact)) | _known_value_leaks(text, contact)
    if kinds:
        raise ContactDataLeak(sorted(kinds))


def redact_value(value: Any, contact: ContactInfo | None) -> Any:
    """Redact every string inside a JSON-like value (dict keys are left alone)."""
    if isinstance(value, str):
        return redact_contacts(value, contact)
    if isinstance(value, dict):
        return {key: redact_value(item, contact) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(item, contact) for item in value]
    return value
