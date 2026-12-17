"""Deterministic honesty rules (layers 2 and 3 of CLAUDE.md) and the inflation pre-judge.

``run_code_checks`` returns honesty_report ``code_checks`` items, whose ``rule`` is one of the
five contract values. ``run_inflation_checks`` returns the cheap pre-judge findings (stronger
verb, proficiency, achievement, expired certification). The contract has no code-check rule
for those, so they are reported as dropped-line reasons, named after the judge issue they match.

``name_not_in_facts`` also covers: contact data, URLs and bare domains in line text (reported by
kind, never by value), well-known employer names and "<name> pvt ltd"-style companies written
in lower case, lower-case words of a certification name, and job titles claimed in any case
("as tech lead", "team lead for ...").
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from app.ai.redact import find_contact_data, redact_contacts
from app.honesty.context import (
    environment_findings,
    expired_qualifier_findings,
    number_context_findings,
    related_facts,
    scope_findings,
)
from app.honesty.ladders import (
    VERB_LEVELS,
    achievement_findings,
    expired_cert_findings,
    proficiency_findings,
    verb_findings,
)
from app.honesty.numbers import unsupported_numbers
from app.honesty.skills import _ALIAS_TO_KEY, expand, find_skills, skill_keys
from app.honesty.text import (
    COMMON_WORDS,
    GENERIC_CAPS,
    STOPWORDS,
    clauses,
    is_common_word,
    sentence_starts,
    stem,
    tokenize,
    word_list,
    word_set,
)

RULES = (
    "missing_fact_ids",
    "unverified_fact",
    "number_not_in_facts",
    "skill_not_verified",
    "name_not_in_facts",
)


# ---------------------------------------------------------------- citation


def is_usable_fact(fact: Any) -> bool:
    """A fact may back a resume line only when verified and not private."""
    return (
        isinstance(fact, dict)
        and fact.get("status") == "verified"
        and fact.get("visibility", "resume") != "private"
    )


def cited_ids(line: dict[str, Any]) -> list[str]:
    ids = line.get("fact_ids") if isinstance(line, dict) else None
    if not isinstance(ids, list):
        return []
    return [i for i in ids if isinstance(i, str) and i]


def citation_checks(
    index: int, line: dict[str, Any], facts_by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    ids = cited_ids(line)
    if not ids:
        return [_check(index, "missing_fact_ids", "The line cites no fact.")]
    out: list[dict[str, Any]] = []
    for fid in ids:
        fact = facts_by_id.get(fid)
        if fact is None:
            out.append(_check(index, "unverified_fact", f"{fid} is not a known fact."))
        elif fact.get("status") != "verified":
            status = fact.get("status") or "unverified"
            out.append(_check(index, "unverified_fact", f"{fid} is {status}, not verified."))
        elif fact.get("visibility", "resume") == "private":
            out.append(_check(index, "unverified_fact", f"{fid} is private, not for a resume."))
    return out


def _check(index: int, rule: str, detail: str) -> dict[str, Any]:
    return {"bullet_index": index, "rule": rule, "detail": detail}


# ---------------------------------------------------------------- numbers


def number_checks(
    index: int, text: str, facts: list[dict[str, Any]], ids: list[str]
) -> list[dict[str, Any]]:
    """Every number, percentage, vague scale, multiplier and absolute must be in a cited fact."""
    out = [
        _check(index, "number_not_in_facts", f"{raw} does not appear in {', '.join(ids)}.")
        for raw in unsupported_numbers(text, facts)
    ]
    out.extend(
        _check(index, "number_not_in_facts", detail)
        for detail in number_context_findings(text, facts)
    )
    return out


# ---------------------------------------------------------------- skills and names


def _fact_haystack(facts: Iterable[dict[str, Any]]) -> set[str]:
    words: set[str] = set()
    for fact in facts:
        for field in ("text", "organization", "title"):
            value = fact.get(field)
            if isinstance(value, str):
                words |= word_set(value)
        for skill in fact.get("skills") or []:
            if isinstance(skill, str):
                words |= word_set(skill)
    return words


def _fact_skill_keys(facts: Iterable[dict[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for fact in facts:
        keys |= skill_keys(s for s in (fact.get("skills") or []) if isinstance(s, str))
        for field in ("text", "title", "organization"):
            value = fact.get(field)
            if isinstance(value, str):
                keys |= {m.key for m in find_skills(value)}
    return expand(keys)


def _present(token: str, hay: set[str]) -> bool:
    low = token.lower().strip("'’.,")
    if low.endswith(("'s", "’s")):
        low = low[:-2]
    candidates = {low, stem(low), low.replace(".", ""), low.replace("-", "")}
    if candidates & hay:
        return True
    parts = [p for p in re.split(r"[-/.&'’]", low) if p]
    return bool(parts) and all(p in hay or stem(p) in hay for p in parts)


_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9]*(?:['’.&+-][A-Za-z0-9]+)*")


def _tech_like(token: str) -> bool:
    if re.fullmatch(r"[A-Za-z]+\d+[A-Za-z0-9]*", token) and re.search(r"[A-Z]", token):
        return len(token) > 1
    if re.search(r"\.(js|net|io)$", token, re.I):
        return True
    return bool(re.search(r"[a-z][A-Z]{2,}$|[a-z](?:Script|Flow|Ops|DB|QL)$", token))


def skill_and_name_checks(
    index: int,
    text: str,
    facts: list[dict[str, Any]],
    verified_skills: set[str],
    allowed_names: set[str],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    verified = skill_keys(verified_skills)
    cited_keys = _fact_skill_keys(facts)
    hay = _fact_haystack(facts)
    for name in allowed_names:
        hay |= word_set(name)

    # Skills and tools from the vocabulary.
    mentions = find_skills(text)
    reported: set[str] = set()
    for m in mentions:
        if m.key in verified or m.key in cited_keys or m.key in reported:
            continue
        reported.add(m.key)
        out.append(_check(index, "skill_not_verified", f"{m.text} is not a verified skill."))
    taken = [(m.start, m.end) for m in mentions]

    # Unknown tech-looking tokens (EC2-style, CamelCase ending like BullMQ, *.js).
    verified_words: set[str] = set()
    for s in verified_skills:
        verified_words |= word_set(s)
    starts = sentence_starts(text)
    name_tokens: list[tuple[int, int, str, bool]] = []  # start, end, text, missing
    for tm in _WORD_RE.finditer(text):
        tok, start, end = tm.group(0), tm.start(), tm.end()
        if any(s <= start < e for s, e in taken):
            continue
        if _tech_like(tok):
            if not _present(tok, hay) and not _present(tok, verified_words):
                key = _ALIAS_TO_KEY.get(tok.lower(), tok)
                if key not in reported:
                    reported.add(key)
                    out.append(
                        _check(index, "skill_not_verified", f"{tok} is not a verified skill.")
                    )
            continue
        if not re.search(r"[A-Z]", tok):
            continue
        low = tok.lower().strip("'’.")
        if low in GENERIC_CAPS or re.fullmatch(r"[\d.]+", low):
            continue
        if start in starts and is_common_word(tok):
            continue
        name_tokens.append((start, end, tok, not _present(tok, hay)))

    # Group adjacent capitalised tokens into names and report each group with a gap once.
    groups: list[list[tuple[int, int, str, bool]]] = []
    for item in name_tokens:
        if groups:
            gap = text[groups[-1][-1][1] : item[0]]
            if re.fullmatch(r"\s+(?:(?:of|&|and|de|-)\s+)?|[\s.]*", gap):
                groups[-1].append(item)
                continue
        groups.append([item])
    named: set[str] = set()
    for group in groups:
        if any(missing for *_rest, missing in group):
            name = text[group[0][0] : group[-1][1]]
            named.add(name.lower())
            out.append(_check(index, "name_not_in_facts", f"'{name}' appears in no cited fact."))
    out.extend(lowercase_name_checks(index, text, hay, named))
    out.extend(certification_name_checks(index, text, hay, named))
    out.extend(title_checks(index, text, facts))
    return out


# ---------------------------------------------------------------- contact data and domains

# A bare domain such as "claims.example.com". The first label needs 2+ characters and the
# top-level domain must be lower case, so "B.Tech", "ASP.NET" and "Node.js" are left alone.
_DOMAIN_RE = re.compile(
    r"(?<![\w@.-])(?:[A-Za-z0-9-]{2,}\.)+(?:com|co\.in|in|io|co|org|net|dev|app|ai|me|xyz|tech|"
    r"site|info|biz|us|uk|cloud|online|page|live)(?![A-Za-z0-9-])(?:/\S*)?"
)
_TECH_DOMAINS = frozenset({"socket.io", "deno.land", "pkg.go.dev", "npmjs.com", "pypi.org"})


def _domains(text: str) -> list[str]:
    return [
        m.group(0)
        for m in _DOMAIN_RE.finditer(text)
        if m.group(0).lower() not in _TECH_DOMAINS and not find_skills(m.group(0))
    ]


def contact_checks(index: int, text: str) -> tuple[list[dict[str, Any]], str]:
    """Contact data, URLs and domains never belong in line text (CLAUDE.md rule 5).

    Returns the findings (naming only the kind, never the value) and the text with every such
    value replaced, so the other rules never echo it in a detail.
    """
    kinds = set(find_contact_data(text, None))
    cleaned = redact_contacts(text, None)
    if _domains(cleaned):
        kinds.add("domain")
        cleaned = _DOMAIN_RE.sub(
            lambda m: "[redacted]" if _domains(m.group(0)) else m.group(0), cleaned
        )
    out = [
        _check(
            index,
            "name_not_in_facts",
            f"the line contains contact data or a link ({kind.replace('_', ' ')}); contact "
            "details and links are added only at render, never in line text.",
        )
        for kind in sorted(kinds)
    ]
    return out, cleaned


# ---------------------------------------------------------------- lowercase names

# Well-known employers and brands, matched in any case. A capitalised name is already caught
# by the capitalised-name rule; this catches "for razorpay and zomato".
KNOWN_ORGS = word_list(
    """
    razorpay zomato swiggy flipkart paytm phonepe infosys tcs wipro hcl hcltech accenture
    cognizant capgemini deloitte kpmg pwc mckinsey netflix uber ola oyo byjus byju's unacademy
    zerodha meesho nykaa myntra freshworks zoho mindtree mphasis ltimindtree lti hexaware
    ibm nvidia qualcomm cisco vmware intel samsung infoedge naukri linkedin twitter facebook
    instagram whatsapp youtube walmart flipkart jpmorgan jpmc barclays hsbc citi citibank
    citigroup goldman wellsfargo amex mastercard paypal stripe atlassian thoughtworks
    reliance jio airtel tata bajaj hdfc icici kotak sbi isro drdo dunzo policybazaar
    bharatpe groww upstox juspay inmobi sharechat dream11 lenskart delhivery zepto blinkit
    bigbasket ather cars24 spinny practo pharmeasy browserstack chargebee druva khatabook
    nutanix dell hp lenovo siemens bosch honeywell ericsson nokia oracle sap salesforce adobe
    amazon google microsoft apple
    """
)
KNOWN_ORG_PHRASES = (
    "tech mahindra",
    "tata consultancy",
    "goldman sachs",
    "morgan stanley",
    "wells fargo",
    "american express",
    "deutsche bank",
    "state bank",
    "axis bank",
    "larsen and toubro",
    "l&t",
    "pine labs",
    "urban company",
    "ola electric",
)
_COMPANY_SUFFIX_RE = re.compile(
    r"(?i)\b(?P<name>(?:[a-z0-9][a-z0-9&.'-]*\s+){1,4}?)"
    r"(?P<suffix>pvt\.?\s+ltd\.?|private\s+limited|ltd\.?|limited|inc\.?|llc|llp|corp\.?|"
    r"corporation|technologies|labs|solutions|systems|infotech|infosystems|analytics|softwares?|"
    r"consultancy|consulting|services|gmbh|ventures|fintech|paytech)\b"
)
# Words that may stand before a company suffix without being a name ("payment services").
GENERIC_ORG_WORDS = word_list(
    """
    cloud data software payment payments banking financial digital it tech technology
    information internal external backend frontend core platform shared web mobile customer
    client partner vendor third-party legacy distributed micro microservices our their its
    his her my the a an and of for with to in on at by from multiple several various many
    batch billing notification notifications support managed
    """
)


def lowercase_name_checks(
    index: int, text: str, hay: set[str], reported: set[str]
) -> list[dict[str, Any]]:
    """Employer or brand names written in lower case that no cited fact holds."""
    out: list[dict[str, Any]] = []

    def report(name: str) -> None:
        key = name.lower()
        if key in reported:
            return
        reported.add(key)
        out.append(_check(index, "name_not_in_facts", f"'{name}' appears in no cited fact."))

    for m in re.finditer(r"[a-z0-9][a-z0-9&'.-]*", text):
        tok = m.group(0).strip(".'")
        if tok in KNOWN_ORGS and not _present(tok, hay) and not find_skills(tok):
            report(tok)
    for phrase in KNOWN_ORG_PHRASES:
        for m in re.finditer(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text):
            if not all(_present(w, hay) for w in phrase.split()):
                report(m.group(0))
    # "deccan paytech pvt ltd", "godavari cloud systems": a name in front of a company suffix.
    for m in _COMPANY_SUFFIX_RE.finditer(text):
        words = [w.strip(".'") for w in m.group("name").split()]
        # Only the words right before the suffix, up to the first stopword.
        name_words: list[str] = []
        for w in reversed(words):
            if w in STOPWORDS:
                break
            name_words.insert(0, w)
        if any(re.search(r"[A-Z]", w) for w in name_words):
            continue  # capitalised names are handled by the capitalised-name rule
        missing = [
            w
            for w in name_words
            if w not in GENERIC_ORG_WORDS
            and not is_common_word(w)
            and not _present(w, hay)
            and not find_skills(w)
            and not re.fullmatch(r"[\d.]+", w)
        ]
        if missing:
            report(" ".join([*name_words, m.group("suffix")]))
    return out


_CERT_RE = re.compile(
    r"(?i)\b(?:certificat\w*|certified|speciali[sz]ation|nanodegree|credentials?|licen[cs]e)\b"
)
_CERT_WORDS = word_list(
    "certificate certificates certification certifications certified specialization "
    "specialisation nanodegree credential credentials licence license course courses program "
    "programme professional associate foundation fundamentals issued expired expiry valid "
    "renewed holds hold earned completed"
)


def certification_name_checks(
    index: int, text: str, hay: set[str], reported: set[str]
) -> list[dict[str, Any]]:
    """In a line about a certification, every lower-case name word must come from a cited fact.

    Capitalised words are already covered by the capitalised-name rule; this catches a made-up
    certification written in lower case ("bharat open learning deep learning specialization").
    """
    if not _CERT_RE.search(text):
        return []
    out: list[dict[str, Any]] = []
    for m in re.finditer(r"(?<![A-Za-z0-9])[a-z][a-z-]*(?![A-Za-z0-9])", text):
        word = m.group(0)
        if (
            word in STOPWORDS
            or word in _CERT_WORDS
            or word in reported
            or is_common_word(word)
            or _present(word, hay)
            or find_skills(word, skill_context=True)
        ):
            continue
        reported.add(word)
        out.append(
            _check(
                index, "name_not_in_facts", f"'{word}' (certification name) is in no cited fact."
            )
        )
    return out


# ---------------------------------------------------------------- titles

_TITLE_HEAD = (
    r"(?:Engineers?|Developers?|Managers?|Directors?|Architects?|Lead|Head|Interns?|Analysts?|"
    r"Consultants?|Scientists?|Officer|President|VP|CTO|CEO|CIO|Programmers?|Administrator|"
    r"Specialist|Trainee|Designer|Tester|Founder|Co-founder|Co-Founder|Executive|Secretary|"
    r"Coordinator|Leaders?)"
)
# The same title heads in lower case, for claims written in any case.
_HEADS_CI = word_list(
    """
    engineer engineers developer developers manager managers director directors architect
    architects lead leads leader leaders head intern interns analyst analysts consultant
    consultants scientist scientists officer president vp cto ceo cio programmer programmers
    administrator specialist trainee designer tester founder co-founder cofounder executive
    secretary coordinator tl em sde swe
    """
)
_CLAIM_MARKER_RE = re.compile(
    r"(?i)(?:\bas|\bpromoted\s+to|\bpromotion\s+to|\brole\s+of|\bposition\s+of|"
    r"\bworked\s+as|\bserved\s+as|\brole:|\bdesignation:?|\btitle:?)"
    r"(?:\s+(?:an?|the|a\s+senior))?\s+"
)
_TITLE_WORD_RE = re.compile(r"[A-Za-z][A-Za-z.&/-]*|[,;:()]|\S")
_TITLE_RE = re.compile(
    r"(?:(?:[A-Z][A-Za-z.&/-]*|of)\s+){0,4}" + _TITLE_HEAD + r"\b"
    r"(?:\s+of\s+[A-Z][A-Za-z&]*(?:\s+[A-Z][A-Za-z&]*)*)?"
)
_CLAIM_BEFORE_RE = re.compile(
    r"(?:\bas(?:\s+an?|\s+the)?|\bpromoted\s+to|\bpromotion\s+to|\brole\s+of|\bposition\s+of|"
    r"\brole:|\bdesignation:?|\btitle:?)\s*$",
    re.IGNORECASE,
)
_ABBREV = {
    "sr": "senior",
    "jr": "junior",
    "engg": "engineering",
    "mgr": "manager",
    "dev": "developer",
    "tech": "technical",
    "swe": "software engineer",
    "sde": "software development engineer",
}


def _title_tokens(title: str) -> frozenset[str]:
    words = re.split(r"[^a-z0-9-]+", title.lower())
    out: set[str] = set()
    for w in words:
        w = w.strip("-")
        if not w or w in {"of", "and", "the", "a", "an"}:
            continue
        out |= set(_ABBREV.get(w, w).split())
    return frozenset(stem(w) for w in out)


def claimed_titles(text: str) -> list[str]:
    """Job titles the line claims for the candidate (at the start, after "as", before "at")."""
    text = text or ""
    starts = sentence_starts(text)
    out: list[str] = []
    for m in _TITLE_RE.finditer(text):
        words = list(re.finditer(r"\S+", m.group(0)))
        # Drop ordinary leading words ("Currently Engineering Manager" -> "Engineering Manager").
        offset = 0
        while len(words) > 1 and (
            words[0].group(0).lower().strip(".") in COMMON_WORDS or words[0].group(0) == "of"
        ):
            if words[0].group(0).lower() in {"senior", "junior", "software", "backend"}:
                break
            offset = words[1].start()
            words = words[1:]
        start = m.start() + offset
        title = m.group(0)[offset:].strip()
        if not title or title.lower() in {"lead", "head"}:
            continue
        after = text[m.end() : m.end() + 6]
        at_start = start in starts
        claimed = (
            (at_start and offset == 0)
            or bool(_CLAIM_BEFORE_RE.search(text[:start]))
            or bool(re.match(r"\s*(?:at|@)\s", after))
        )
        if claimed:
            out.append(title)
    found = [" ".join(t.lower().split()) for t in out]
    for title in _claimed_titles_any_case(text):
        key = " ".join(title.lower().split())
        # Skip what the capitalised scan already found ("Director" inside "Director of X").
        if not any(re.search(rf"(?<![a-z]){re.escape(key)}(?![a-z])", f) for f in found):
            found.append(key)
            out.append(title)
    return out


def _title_from(words: list[str]) -> str | None:
    """The title in ``words`` ("tech lead for X" -> "tech lead"), or None without a head."""
    taken: list[str] = []
    for w in words[:5]:
        low = w.lower().strip(".")
        if low in _HEADS_CI:
            taken.append(w)
            continue
        if not re.fullmatch(r"[a-z][a-z.&/-]*", low) or low in STOPWORDS or low in VERB_LEVELS:
            break
        taken.append(w)
    heads = [i for i, w in enumerate(taken) if w.lower().strip(".") in _HEADS_CI]
    if not heads:
        return None
    return " ".join(taken[: heads[-1] + 1])


def _claimed_titles_any_case(text: str) -> list[str]:
    """Titles claimed in any case: after "as" / "promoted to" / "role of", or opening a clause.

    "as tech lead", "promoted to team leader", "team lead for Java microservices".
    """
    out: list[str] = []
    for m in _CLAIM_MARKER_RE.finditer(text):
        words = _TITLE_WORD_RE.findall(text[m.end() : m.end() + 80])
        title = _title_from(words)
        if title:
            out.append(title)
    for clause in clauses(tokenize(text)):
        words = [t.text for t in clause if t.text != ","]
        # Drop ordinary leading words ("Currently", "Now"); a leading verb means no title.
        while words and words[0].lower() in _TITLE_LEADING:
            words = words[1:]
        title = _title_from(words[:4])
        if title and title.lower() not in {"lead", "head", "leads", "heads"}:
            out.append(title)
    return out


_TITLE_LEADING = word_list(
    "currently now presently formerly previously recently also then later ex former current"
)


def title_checks(index: int, text: str, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    claims = claimed_titles(text)
    if not claims:
        return []
    supported: list[frozenset[str]] = []
    for fact in facts:
        # The issuer or employer may be named with the title ("Nimbus Certified ... Architect").
        org = fact.get("organization")
        org_tokens = _title_tokens(org) if isinstance(org, str) else frozenset()
        title = fact.get("title")
        if isinstance(title, str) and title.strip():
            supported.append(_title_tokens(title) | org_tokens)
        supported.extend(
            _title_tokens(t) | org_tokens for t in claimed_titles(str(fact.get("text") or ""))
        )
    out: list[dict[str, Any]] = []
    for claim in claims:
        tokens = _title_tokens(claim)
        if tokens and not any(tokens <= s for s in supported):
            out.append(
                _check(
                    index,
                    "name_not_in_facts",
                    f"title '{claim}' is not the title of any cited fact.",
                )
            )
    return out


# ---------------------------------------------------------------- public API


def _indexed(bullets: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    out: list[tuple[int, dict[str, Any]]] = []
    for pos, bullet in enumerate(bullets):
        index = pos
        if isinstance(bullet, dict) and isinstance(bullet.get("bullet_index"), int):
            index = bullet["bullet_index"]
        out.append((index, bullet if isinstance(bullet, dict) else {}))
    return out


def run_code_checks(
    bullets: list[dict[str, Any]],
    facts_by_id: dict[str, dict[str, Any]],
    verified_skills: set[str],
    allowed_names: set[str],
) -> list[dict[str, Any]]:
    """honesty_report ``code_checks`` items for each ``{"text", "fact_ids"}`` line.

    ``bullet_index`` is the line's position in ``bullets`` unless the line carries its own
    ``bullet_index`` (check_draft passes -1 for the summary). A line that fails the citation
    check gets only that failure: no other check runs on it.
    """
    out: list[dict[str, Any]] = []
    for index, bullet in _indexed(bullets):
        failures = citation_checks(index, bullet, facts_by_id)
        if failures:
            out.extend(failures)
            continue
        ids = cited_ids(bullet)
        facts = [facts_by_id[i] for i in ids]
        text = bullet.get("text") if isinstance(bullet.get("text"), str) else ""
        contact, text = contact_checks(index, text)
        out.extend(contact)
        out.extend(number_checks(index, text, facts, ids))
        out.extend(skill_and_name_checks(index, text, facts, verified_skills, allowed_names))
    return out


def run_inflation_checks(
    bullets: list[dict[str, Any]],
    facts_by_id: dict[str, dict[str, Any]],
    *,
    today: str | None = None,
) -> list[dict[str, Any]]:
    """Cheap pre-judge findings: ``{"bullet_index", "issue", "detail"}``.

    ``issue`` uses the judge vocabulary: ``stronger_verb`` (verb, proficiency or achievement
    ladder) or ``unsupported_meaning`` (an expired certification called current). Lines that
    fail the citation check are skipped (they are dropped anyway).
    """
    today = today or datetime.now(UTC).strftime("%Y-%m")
    out: list[dict[str, Any]] = []
    for index, bullet in _indexed(bullets):
        if citation_checks(index, bullet, facts_by_id):
            continue
        ids = cited_ids(bullet)
        facts = [facts_by_id[i] for i in ids]
        text = bullet.get("text") if isinstance(bullet.get("text"), str) else ""
        # Selective citation: other verified facts about the same project or certificate.
        related = related_facts(text, ids, facts_by_id, is_usable_fact)
        for detail in verb_findings(text, facts, related):
            out.append({"bullet_index": index, "issue": "stronger_verb", "detail": detail})
        for detail in proficiency_findings(text, facts):
            out.append({"bullet_index": index, "issue": "stronger_verb", "detail": detail})
        for detail in achievement_findings(text, facts):
            out.append({"bullet_index": index, "issue": "stronger_verb", "detail": detail})
        for detail in expired_cert_findings(text, facts, today):
            out.append({"bullet_index": index, "issue": "unsupported_meaning", "detail": detail})
        for detail in expired_qualifier_findings(text, facts, related, today):
            out.append({"bullet_index": index, "issue": "unsupported_meaning", "detail": detail})
        for detail in environment_findings(text, facts):
            out.append({"bullet_index": index, "issue": "unsupported_meaning", "detail": detail})
        for detail in scope_findings(text, facts):
            out.append({"bullet_index": index, "issue": "bigger_scope", "detail": detail})
    return out


def verified_skills_of(facts_by_id: dict[str, dict[str, Any]]) -> set[str]:
    """Every skill name held by a verified, resume-visible fact (skills lists and skill facts)."""
    names: set[str] = set()
    for fact in facts_by_id.values():
        if not is_usable_fact(fact):
            continue
        names |= {s for s in (fact.get("skills") or []) if isinstance(s, str) and s.strip()}
        if fact.get("type") == "skill" and isinstance(fact.get("text"), str):
            names.add(fact["text"])
    return names
