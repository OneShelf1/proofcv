"""Shared types and the code checks every imported fact goes through.

A fact dict has the keys of an ``extracted_facts`` item (type, text, organization, title,
start_date, end_date, metrics, skills, source_quote, confidence) plus ``id``, ``status``
(always ``unverified`` on import), ``visibility`` (``resume``) and ``evidence``.

``evidence`` is one line per source: ``<source>[ (<where>)]: <quote>``, where ``<source>`` is
one of the API's ``Evidence.source`` values (resume_pdf, resume_docx, linkedin_export, github,
brain_dump) and the quote is whitespace-collapsed. :func:`parse_evidence` reads it back.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from app.ai.redact import find_contact_data
from app.domain import ContactInfo
from app.importers.private import is_biodata_fact, is_private_fact, parse_private_line
from app.importers.support import (
    date_supported,
    org_supported,
    quote_too_short,
    skill_name,
    skill_supported,
    text_supported,
    title_supported,
    unsupported_text_numbers,
    window,
)
from app.importers.text import (
    YEAR_MONTH_RE,
    collapse,
    metric_supported,
    quote_in,
    unsupported_numbers,
)

FACT_TYPES = (
    "role",
    "bullet",
    "skill",
    "education",
    "project",
    "certification",
    "award",
    "language",
)

# ImportResult.kind (the sources.kind enum) -> Evidence.source in the API contract.
EVIDENCE_SOURCE = {
    "pdf": "resume_pdf",
    "docx": "resume_docx",
    "linkedin": "linkedin_export",
    "github": "github",
    "braindump": "brain_dump",
}

NO_AI_WARNING = (
    "AI extraction is not available, so no facts were extracted from this file. "
    "The text was saved: add facts by form."
)

_EVIDENCE_LINE_RE = re.compile(r"^(?P<source>[a-z_]+)(?: \((?P<where>[^)]*)\))?: (?P<quote>.*)$")
_EVIDENCE_SOURCES = frozenset(EVIDENCE_SOURCE.values())
# Contact data that the shared detectors may not flag in a short fact: a redaction mark, an
# @handle, any URL or bare profile/portfolio host, an obfuscated email.
_CONTACT_LEFTOVER_RE = re.compile(
    r"\[redacted\]|@|https?://|www\.|linkedin\.com|github\.com|"
    r"[\w-]+\.(?:github\.io|gitlab\.io|vercel\.app|netlify\.app|pages\.dev|herokuapp\.com|"
    r"web\.app|firebaseapp\.com|wordpress\.com|blogspot\.com|notion\.site|hashnode\.dev)\b|"
    r"[\[(]\s*at\s*[\])]|\s\[\s*dot\s*\]\s",
    re.I,
)
# Facts the candidate states about a thing (not a claim about their work).
_NAME_TYPES = ("skill", "language")
_CLAIM_TYPES = ("bullet", "award", "project")
_HEADER_TYPES = ("role", "education", "certification")


class ImportFailed(ValueError):  # noqa: N818 - reads as "the import failed"
    """The input cannot be imported (corrupt file, unknown user, ...).

    The message is safe to show to the candidate and to log: it never holds file content.
    """


@dataclass
class ImportResult:
    kind: str  # pdf | docx | linkedin | github | braindump (sources.kind)
    label: str
    source_text: str  # contact data, biodata and private answers already removed
    facts: list[dict]
    contact: ContactInfo | None = None
    private_answers: dict | None = None
    warnings: list[str] = field(default_factory=list)
    # Contact details found in the source when the candidate already has a contact record: not
    # saved (an import never overwrites it); the app shows them masked so the candidate can
    # confirm them with PUT /app/contact. Set by the web layer after persisting.
    contact_suggested: ContactInfo | None = None


def make_evidence(kind: str, quote: str, where: str | None = None) -> str:
    source = EVIDENCE_SOURCE.get(kind, kind)
    loc = f" ({where})" if where else ""
    return f"{source}{loc}: {collapse(quote)}"


def parse_evidence(evidence: str | None) -> list[dict]:
    """``[{"source", "where", "quote"}]`` from an evidence string, one entry per source line.

    ``source`` is always one of the API's ``Evidence.source`` values; a line that does not
    start with one (free text from an older merge) is skipped, so the result maps straight
    onto the contract's ``Evidence`` object (``{"source": e["source"], "quote": e["quote"]}``).
    """
    out = []
    for line in (evidence or "").splitlines():
        m = _EVIDENCE_LINE_RE.match(line)
        if m and m.group("source") in _EVIDENCE_SOURCES:
            out.append(
                {"source": m.group("source"), "where": m.group("where"), "quote": m.group("quote")}
            )
    return out


def new_fact(
    *,
    kind: str,
    type: str,  # noqa: A002 - the contract's field name
    text: str,
    source_quote: str,
    organization: str | None = None,
    title: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    metrics: list[dict] | None = None,
    skills: list[str] | None = None,
    confidence: float = 1.0,
    where: str | None = None,
) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "type": type,
        "text": text,
        "organization": organization or None,
        "title": title or None,
        "start_date": start_date,
        "end_date": end_date,
        "metrics": list(metrics or []),
        "skills": list(skills or []),
        "source_quote": source_quote,
        "confidence": confidence,
        "status": "unverified",
        "visibility": "resume",
        "evidence": make_evidence(kind, source_quote, where),
    }


def _short(text: str, limit: int = 70) -> str:
    text = collapse(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _str_or_none(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _date_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and YEAR_MONTH_RE.match(value) else None


class FactChecker:
    """Runs the code checks on proposed facts and collects warnings and private answers.

    ``source_text`` is the stored source text every quote must be a span of. ``contact`` is
    the candidate's contact (found or stored): a fact holding any of it is dropped.

    Proposals from the AI pass through :meth:`check_all` with ``code=False``: keys starting
    with ``_`` are removed first, so a model cannot claim extra backing. Code importers pass
    ``code=True`` and may set ``_where`` (where in the source) and ``_support`` (the other
    cells of the same row, which back a role's company and dates the way nearby lines do in a
    resume).
    """

    def __init__(self, kind: str, source_text: str, contact: ContactInfo | None = None) -> None:
        self.kind = kind
        self.source_text = source_text
        self.contact = contact
        self.warnings: list[str] = []
        self.private_answers: dict = {}
        self.counts = {
            "bad_quote": 0,
            "bad_metric": 0,
            "unbacked": 0,
            "private": 0,
            "biodata": 0,
            "contact": 0,
            "invalid": 0,
        }
        self.cleared = {"skills": 0, "organization": 0, "dates": 0}

    def _drop(self, reason: str, counter: str, fact: dict, detail: str = "") -> None:
        self.counts[counter] += 1
        text = _short(str(fact.get("text") or fact.get("source_quote") or ""))
        if counter in ("private", "biodata", "contact"):
            text = ""  # never echo private or personal values into warnings
        msg = f"Dropped a proposed fact: {reason}"
        if detail:
            msg += f" ({detail})"
        if text:
            msg += f': "{text}"'
        self.warnings.append(msg)

    def _holds_contact(self, raw: dict) -> bool:
        blob = " ".join(
            str(raw.get(k) or "") for k in ("text", "organization", "title", "source_quote")
        )
        blob += " " + " ".join(s for s in raw.get("skills") or [] if isinstance(s, str))
        return bool(_CONTACT_LEFTOVER_RE.search(blob) or find_contact_data(blob, self.contact))

    def check(self, raw: object) -> dict | None:
        """A clean, unverified fact dict, or None when the proposal fails a check."""
        if not isinstance(raw, dict):
            self.counts["invalid"] += 1
            self.warnings.append("Dropped a proposed fact that is not an object.")
            return None
        ftype = raw.get("type")
        text = _str_or_none(raw.get("text"))
        quote = raw.get("source_quote") if isinstance(raw.get("source_quote"), str) else ""
        if ftype not in FACT_TYPES or not text or not quote.strip():
            self._drop("it has no valid type, text or source quote", "invalid", raw)
            return None
        if is_private_fact(raw):
            self.counts["private"] += 1
            parsed = parse_private_line(f"{quote}\n{text}")
            for key, value in parsed.items():
                self.private_answers.setdefault(key, value)
            if not parsed:
                self.private_answers.setdefault("notes", []).append(collapse(quote))
            self.warnings.append(
                "Moved a salary, notice-period, relocation or work-authorisation detail to private "
                "form answers; it never goes on a resume."
            )
            return None
        if is_biodata_fact(raw):
            self._drop("personal biodata never goes on a resume", "biodata", raw)
            return None
        if self._holds_contact(raw):
            self._drop("it holds contact details", "contact", raw)
            return None
        if not quote_in(quote, self.source_text):
            self._drop("its quote is not in the source text", "bad_quote", raw)
            return None

        title = _str_or_none(raw.get("title"))
        organization = _str_or_none(raw.get("organization"))
        support = raw.get("_support") if isinstance(raw.get("_support"), str) else ""
        # What may back each part: the quote itself, or (for a role's company, title and dates,
        # and for how a fact is worded) the lines around it.
        quote_backing = f"{quote}\n{support}" if support else quote
        near = window(quote, self.source_text) + ("\n" + support if support else "")

        if ftype in _CLAIM_TYPES and quote_too_short(quote):
            self._drop("its quote is too short to back a claim", "unbacked", raw)
            return None
        if ftype in _NAME_TYPES and not skill_supported(skill_name(text), quote_backing):
            self._drop(f"the {ftype} is not written in its quote", "unbacked", raw)
            return None
        if ftype in _HEADER_TYPES and title:
            if not title_supported(title, near):
                self._drop("its title is not in the source next to its quote", "unbacked", raw)
                return None
            extra = unsupported_numbers(title, near)
            if extra:
                self._drop("a number in its title is not in the source", "bad_metric", raw)
                return None
        if not text_supported(text, near):
            self._drop("its wording is not backed by its quote", "unbacked", raw)
            return None
        extra = unsupported_text_numbers(text, quote_backing, self.source_text)
        if extra:
            self._drop("a number is not in its quote", "bad_metric", raw, f"{extra[0]:g}")
            return None

        metrics = []
        raw_metrics = raw.get("metrics") if isinstance(raw.get("metrics"), list) else []
        for m in raw_metrics:
            value = m.get("value") if isinstance(m, dict) else None
            if isinstance(value, bool) or not isinstance(value, int | float):
                self._drop("a metric is not a number", "bad_metric", raw)
                return None
            unit = str(m.get("unit") or "")
            if not metric_supported(value, unit, quote_backing):
                self._drop(
                    "a number is not in its quote", "bad_metric", raw, f"{value:g} {unit}".strip()
                )
                return None
            metrics.append({"value": value, "unit": unit})

        skills = []
        for s in raw.get("skills") or []:
            if not isinstance(s, str) or not s.strip():
                continue
            if skill_supported(s.strip(), quote_backing):
                skills.append(s.strip())
            else:
                self.cleared["skills"] += 1
                self.warnings.append(
                    f'Removed the skill "{_short(s, 40)}" from a proposed fact: its quote does '
                    "not name it."
                )
        if ftype in _HEADER_TYPES and organization and not org_supported(organization, near):
            self.cleared["organization"] += 1
            self.warnings.append(
                f'Cleared the organisation "{_short(organization, 40)}" from a proposed fact: '
                "the source does not name it next to the quote. Add it when you verify the fact."
            )
            organization = None
        dates = {}
        for key in ("start_date", "end_date"):
            value = _date_or_none(raw.get(key))
            if value and not date_supported(value, near):
                self.cleared["dates"] += 1
                value = None
            dates[key] = value

        confidence = raw.get("confidence")
        if isinstance(confidence, bool) or not isinstance(confidence, int | float):
            confidence = 0.5
        confidence = min(1.0, max(0.0, float(confidence)))
        return new_fact(
            kind=self.kind,
            type=ftype,
            text=text,
            source_quote=quote,
            organization=organization,
            title=title,
            start_date=dates["start_date"],
            end_date=dates["end_date"],
            metrics=metrics,
            skills=skills,
            confidence=confidence,
            where=_str_or_none(raw.get("_where")),
        )

    def check_all(self, proposals: list, *, code: bool = False) -> list[dict]:
        """Check every proposal. ``code=False`` (AI output) strips ``_`` keys first."""
        out = []
        for raw in proposals or []:
            if not code and isinstance(raw, dict):
                raw = {k: v for k, v in raw.items() if not str(k).startswith("_")}
            fact = self.check(raw)
            if fact is not None:
                out.append(fact)
        if self.cleared["dates"]:
            self.warnings.append(
                f"Cleared {self.cleared['dates']} date(s) the source does not state next to the "
                "fact (a month is never guessed). Add them when you verify the facts."
            )
            self.cleared["dates"] = 0
        return out
