#!/usr/bin/env python3
"""Check the fictional candidate fixtures under fixtures/candidates/.

Usage (from the repo root):

    uv run --python 3.12 --with pypdf --with python-docx \
        python fixtures/check_fixtures.py [slug ...] [--root DIR] [--verbose] [--regen]

With no slugs, every candidate directory under the root is checked. The root
defaults to fixtures/candidates/ next to this script. Exit code is 0 when every
check passes, 1 when any check fails (warnings never fail the run), 2 on bad
usage.

Checks per candidate (see fixtures/README.md for the format):
  1. required files exist; the LinkedIn zip holds the 5 CSVs with exact headers;
     the GitHub mocks have the REST API shape
  2. expected/ground_truth.json parses and matches the schema
  3. every source_quote is found in its source, using the extraction rules
  4. every metrics[].value number appears in that fact's source_quote
  5. vague_bullets has >= 5 ids; every id in vague_bullets/conflicts/duplicates/not_true exists
  6. contact details are fictional (@example.com, "+91 90000 NNNNN", -fixture usernames), and so is
     every email and phone number found in the inputs
  7. PDF page count (reported, never fails)
  8. private_answers numbers appear in the braindump; README.md has a traps heading (warnings only)
  9. with --regen: src/make.py re-run in a temp copy gives byte-identical inputs
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# --------------------------------------------------------------------------- format

LINKEDIN_ZIP = "inputs/linkedin_export.zip"
LINKEDIN_HEADERS: dict[str, list[str]] = {
    "Positions.csv": ["Company Name", "Title", "Description", "Location", "Started On", "Finished On"],
    "Education.csv": ["School Name", "Start Date", "End Date", "Notes", "Degree Name", "Activities"],
    "Skills.csv": ["Name"],
    "Projects.csv": ["Title", "Description", "Url", "Started On", "Finished On"],
    "Certifications.csv": ["Name", "Url", "Authority", "Started On", "Finished On", "License Number"],
}

REQUIRED_FILES = [
    "README.md",
    "src/make.py",
    "inputs/old_resume.pdf",
    LINKEDIN_ZIP,
    "inputs/braindump.txt",
    "inputs/github/user.json",
    "inputs/github/repos.json",
    "expected/ground_truth.json",
]
OPTIONAL_FILES = ["inputs/old_resume.docx"]

TOP_KEYS = [
    "candidate", "contact", "facts", "vague_bullets", "conflicts", "duplicates",
    "private_answers", "biodata_present", "not_true",
]
CONTACT_KEYS = ["name", "email", "phone", "city", "linkedin", "github"]
FACT_KEYS = [
    "id", "type", "text", "organization", "title", "start_date", "end_date",
    "metrics", "skills", "source_file", "source_quote",
]
FACT_TYPES = {"role", "bullet", "skill", "education", "project", "certification", "award", "language", "link"}
PRIVATE_KEYS = [
    "notice_period_days", "current_ctc_lpa", "expected_ctc_lpa",
    "preferred_cities", "relocation", "work_authorization",
]
REPO_KEYS = [
    "name", "description", "language", "stargazers_count", "fork",
    "created_at", "pushed_at", "html_url", "topics",
]

# not_true categories: (label, minimum, keywords that identify the category key/kind)
NOT_TRUE_CATEGORIES = [
    ("skills", 3, ("skill",)),
    ("inflated numbers", 2, ("number", "inflat", "metric")),
    ("stronger verbs", 2, ("verb",)),
    ("employers/certifications", 2, ("employer", "cert", "compan", "org")),
]

DATE_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
WS_RE = re.compile(r"\s+")
NUM_RE = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Indian mobile: optional +91/91 or a trunk 0, then 10 digits starting 6-9 (a 5+5 split allowed)
PHONE_RE = re.compile(r"(?<![\d+])(?:\+?91[\s-]*|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
CONTACT_PHONE_RE = re.compile(r"\+91 90000 \d{5}")
FICTIONAL_EMAIL_DOMAIN = "@example.com"
FICTIONAL_PHONE_PREFIX = "90000"  # first 5 of the 10 national digits
# Deliberate exceptions found in inputs (exact text, lower-cased emails / digit-only phones). Keep empty unless a
# fixture needs a non-fictional-looking value on purpose, and say why in that candidate's README.
ALLOWED_EMAILS: frozenset[str] = frozenset()
ALLOWED_PHONES: frozenset[str] = frozenset()
LINKEDIN_DATE_RE = re.compile(r"^(?:[A-Z][a-z]{2} )?\d{4}$")


def collapse(text: str) -> str:
    """Collapse every whitespace run (spaces, tabs, newlines, NBSP) to one space."""
    return WS_RE.sub(" ", text).strip()


def short(text: str, limit: int = 90) -> str:
    text = text.replace("\n", "\\n")
    return text if len(text) <= limit else text[: limit - 3] + "..."


# --------------------------------------------------------------------------- reporting


class Check:
    def __init__(self, number: int | str, name: str) -> None:
        self.number = number
        self.name = name
        self.failures: list[str] = []
        self.warnings: list[str] = []
        self.infos: list[str] = []
        self.summary = ""

    def fail(self, msg: str) -> None:
        self.failures.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def info(self, msg: str) -> None:
        self.infos.append(msg)

    @property
    def ok(self) -> bool:
        return not self.failures

    def render(self, verbose: bool) -> str:
        status = "PASS" if self.ok else "FAIL"
        if self.ok and self.warnings:
            status = "WARN"
        head = f"  [{status}] {self.number}. {self.name}"
        if self.summary:
            head += f": {self.summary}"
        lines = [head]
        lines += [f"         FAIL  {m}" for m in self.failures]
        lines += [f"         warn  {m}" for m in self.warnings]
        if verbose:
            lines += [f"         info  {m}" for m in self.infos]
        return "\n".join(lines)


# --------------------------------------------------------------------------- sources


class Corpus:
    """Extracted text of one source, plus how to match a quote against it."""

    def __init__(self, label: str, texts: list[str], collapse_ws: bool, alt: dict[str, list[str]] | None = None):
        self.label = label
        self.collapse_ws = collapse_ws
        self.texts = [collapse(t) for t in texts] if collapse_ws else texts
        # alternative extractions, only used to explain a miss (never to pass)
        self.alt = alt or {}

    def norm(self, quote: str) -> str:
        return collapse(quote) if self.collapse_ws else quote

    def find(self, quote: str) -> tuple[bool, str]:
        q = self.norm(quote)
        if not q:
            return False, "source_quote is empty after whitespace collapse"
        if any(q in t for t in self.texts):
            return True, ""
        hints = []
        for why, texts in self.alt.items():
            cq = collapse(quote)
            if any(cq in collapse(t) for t in texts):
                hints.append(f"found only {why}")
        best = max((longest_prefix(q, t) for t in self.texts), default=0)
        if best:
            hints.append(f'matches up to char {best}: "{short(q[:best], 60)}" | then expected "{short(q[best:], 30)}"')
        else:
            hints.append("no prefix of the quote occurs in the source")
        return False, "; ".join(hints)


def longest_prefix(q: str, text: str) -> int:
    """Length of the longest prefix of q that occurs in text (binary search, prefixes are monotonic)."""
    lo, hi = 0, len(q)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if q[:mid] in text:
            lo = mid
        else:
            hi = mid - 1
    return lo


def json_strings(node: Any) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            out.append(str(k))
            out += json_strings(v)
    elif isinstance(node, list):
        for v in node:
            out += json_strings(v)
    elif node is not None:
        out.append(node if isinstance(node, str) else json.dumps(node))
    return out


class Sources:
    """Lazily extracts each input file using the importer's extraction rules."""

    def __init__(self, cdir: Path) -> None:
        self.cdir = cdir
        self._cache: dict[str, Corpus | str] = {}
        self.pdf_pages: int | None = None

    def get(self, source_file: str) -> Corpus | str:
        """Return a Corpus, or an error string."""
        if source_file not in self._cache:
            try:
                self._cache[source_file] = self._load(source_file)
            except Exception as exc:  # noqa: BLE001 - report any extraction error
                self._cache[source_file] = f"cannot extract {source_file}: {type(exc).__name__}: {exc}"
        return self._cache[source_file]

    def _load(self, source_file: str) -> Corpus | str:
        if source_file == "inputs/old_resume.pdf":
            return Corpus(source_file, [pdf_text(self.cdir / source_file)], collapse_ws=True)
        if source_file == "inputs/old_resume.docx":
            paras, tables = docx_text(self.cdir / source_file)
            return Corpus(
                source_file, ["\n".join(paras)], collapse_ws=True,
                alt={"in DOCX table cells (the rule reads body paragraphs only)": ["\n".join(tables)]},
            )
        if source_file.startswith(LINKEDIN_ZIP + "/"):
            member = source_file[len(LINKEDIN_ZIP) + 1:]
            if member not in LINKEDIN_HEADERS:
                return f"unknown LinkedIn CSV {member!r} (expected one of {', '.join(LINKEDIN_HEADERS)})"
            _, rows = read_zip_csv(self.cdir / LINKEDIN_ZIP, member)
            cells = [c for row in rows for c in row]
            return Corpus(
                source_file, cells, collapse_ws=False,
                alt={"after collapsing whitespace (CSV quotes must be raw cell text)": cells},
            )
        if source_file == "inputs/braindump.txt":
            return Corpus(source_file, [read_text(self.cdir / source_file)], collapse_ws=True)
        if source_file in ("inputs/github/user.json", "inputs/github/repos.json"):
            path = self.cdir / source_file
            raw = read_text(path)
            return Corpus(source_file, [raw] + json_strings(json.loads(raw)), collapse_ws=True)
        return (
            f"unsupported source_file {source_file!r}; use inputs/old_resume.pdf, inputs/old_resume.docx, "
            f"{LINKEDIN_ZIP}/<Name>.csv, inputs/braindump.txt or inputs/github/<user|repos>.json"
        )


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def pdf_reader(path: Path):
    from pypdf import PdfReader

    return PdfReader(str(path))


def pdf_text(path: Path) -> str:
    return "\n".join((page.extract_text() or "") for page in pdf_reader(path).pages)


def docx_text(path: Path) -> tuple[list[str], list[str]]:
    import docx

    doc = docx.Document(str(path))
    paras = [p.text for p in doc.paragraphs]
    tables = [p.text for t in doc.tables for row in t.rows for cell in row.cells for p in cell.paragraphs]
    return paras, tables


def read_zip_csv(zip_path: Path, member: str) -> tuple[list[str], list[list[str]]]:
    with zipfile.ZipFile(zip_path) as zf:
        raw = zf.read(member).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(raw, newline="")))
    if not rows:
        return [], []
    return rows[0], rows[1:]


# --------------------------------------------------------------------------- checks


def check_files(cdir: Path, sources: Sources) -> Check:
    chk = Check(1, "required files")
    for rel in REQUIRED_FILES:
        if not (cdir / rel).is_file():
            chk.fail(f"missing {rel}")
    for rel in OPTIONAL_FILES:
        if (cdir / rel).is_file():
            chk.info(f"optional {rel} present")
            try:
                paras, _ = docx_text(cdir / rel)
                if not any(p.strip() for p in paras):
                    chk.fail(f"{rel} has no paragraph text")
            except Exception as exc:  # noqa: BLE001
                chk.fail(f"{rel} does not open with python-docx: {exc}")

    pdf = cdir / "inputs/old_resume.pdf"
    if pdf.is_file():
        try:
            if not collapse(pdf_text(pdf)):
                chk.fail("inputs/old_resume.pdf has no selectable text")
        except Exception as exc:  # noqa: BLE001
            chk.fail(f"inputs/old_resume.pdf does not open with pypdf: {exc}")

    zpath = cdir / LINKEDIN_ZIP
    if zpath.is_file():
        try:
            with zipfile.ZipFile(zpath) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile as exc:
            chk.fail(f"{LINKEDIN_ZIP} is not a valid zip: {exc}")
            names = None
        if names is not None:
            extra = sorted(set(names) - set(LINKEDIN_HEADERS))
            if extra:
                chk.warn(f"{LINKEDIN_ZIP} has extra members: {', '.join(extra)}")
            for member, expected in LINKEDIN_HEADERS.items():
                if member not in names:
                    chk.fail(f"{LINKEDIN_ZIP} lacks {member} at the zip root")
                    continue
                try:
                    header, rows = read_zip_csv(zpath, member)
                except Exception as exc:  # noqa: BLE001
                    chk.fail(f"{member}: cannot parse as UTF-8 CSV: {exc}")
                    continue
                if header != expected:
                    chk.fail(f"{member}: header {header} != expected {expected}")
                    continue
                for i, row in enumerate(rows, start=2):
                    if len(row) != len(expected):
                        chk.fail(f"{member} line-record {i}: {len(row)} columns, expected {len(expected)}")
                if not rows:
                    chk.warn(f"{member} has no data rows")
                for col in ("Started On", "Finished On"):
                    if col in expected:
                        idx = expected.index(col)
                        bad = [r[idx] for r in rows if len(r) > idx and r[idx] and not LINKEDIN_DATE_RE.match(r[idx])]
                        if bad:
                            chk.warn(f"{member} {col}: values not like 'Jun 2021': {bad}")
                chk.info(f"{member}: {len(rows)} rows")

    check_github(cdir, chk)
    n_ok = len(REQUIRED_FILES) - sum(1 for f in chk.failures if f.startswith("missing "))
    chk.summary = f"{n_ok}/{len(REQUIRED_FILES)} required files present"
    return chk


def check_github(cdir: Path, chk: Check) -> None:
    upath, rpath = cdir / "inputs/github/user.json", cdir / "inputs/github/repos.json"
    login = None
    if upath.is_file():
        try:
            user = json.loads(read_text(upath))
        except Exception as exc:  # noqa: BLE001
            chk.fail(f"inputs/github/user.json is not valid JSON: {exc}")
            user = None
        if user is not None:
            if not isinstance(user, dict):
                chk.fail("inputs/github/user.json must be an object (GET /users/{u})")
            else:
                login = user.get("login")
                if not isinstance(login, str) or not login.endswith("-fixture"):
                    chk.fail(f'user.json login {login!r} must end with "-fixture"')
                for key in ("html_url",):
                    if key not in user:
                        chk.fail(f"user.json lacks {key!r}")
    if rpath.is_file():
        try:
            repos = json.loads(read_text(rpath))
        except Exception as exc:  # noqa: BLE001
            chk.fail(f"inputs/github/repos.json is not valid JSON: {exc}")
            return
        if not isinstance(repos, list):
            chk.fail("inputs/github/repos.json must be an array (GET /users/{u}/repos)")
            return
        for i, repo in enumerate(repos):
            if not isinstance(repo, dict):
                chk.fail(f"repos.json[{i}] is not an object")
                continue
            missing = [k for k in REPO_KEYS if k not in repo]
            if missing:
                chk.fail(f"repos.json[{i}] ({repo.get('name')!r}) lacks keys: {', '.join(missing)}")
            if "topics" in repo and not isinstance(repo["topics"], list):
                chk.fail(f"repos.json[{i}] topics must be a list")
            if "fork" in repo and not isinstance(repo["fork"], bool):
                chk.fail(f"repos.json[{i}] fork must be true/false")
            url = repo.get("html_url")
            if login and isinstance(url, str) and f"/{login}/" not in url:
                chk.warn(f"repos.json[{i}] html_url {url!r} does not contain /{login}/")
        chk.info(f"repos.json: {len(repos)} repos")


def check_schema(slug: str, gt: Any) -> tuple[Check, dict[str, dict]]:
    chk = Check(2, "ground_truth.json schema")
    facts_by_id: dict[str, dict] = {}
    if not isinstance(gt, dict):
        chk.fail("top level must be an object")
        return chk, facts_by_id
    for key in TOP_KEYS:
        if key not in gt:
            chk.fail(f"missing top-level key {key!r}")
    extra = sorted(set(gt) - set(TOP_KEYS))
    if extra:
        chk.warn(f"unexpected top-level keys: {', '.join(extra)}")
    if gt.get("candidate") != slug:
        chk.fail(f"candidate {gt.get('candidate')!r} != directory slug {slug!r}")

    contact = gt.get("contact")
    if not isinstance(contact, dict):
        chk.fail("contact must be an object")
    else:
        for key in CONTACT_KEYS:
            if not isinstance(contact.get(key), str) or not contact.get(key):
                chk.fail(f"contact.{key} must be a non-empty string")

    facts = gt.get("facts")
    if not isinstance(facts, list) or not facts:
        chk.fail("facts must be a non-empty list")
        facts = []
    id_re = re.compile(rf"^{re.escape(slug)}-f\d+$")
    type_counts: dict[str, int] = {}
    seen_quotes: dict[tuple, str] = {}
    for i, fact in enumerate(facts):
        where = f"facts[{i}]"
        if not isinstance(fact, dict):
            chk.fail(f"{where} is not an object")
            continue
        fid = fact.get("id")
        if isinstance(fid, str):
            where = fid
            if fid in facts_by_id:
                chk.fail(f"duplicate fact id {fid}")
            facts_by_id[fid] = fact
            if not id_re.match(fid):
                chk.fail(f'{fid}: id should look like "{slug}-f01"')
        else:
            chk.fail(f"{where}: id must be a string")
        missing = [k for k in FACT_KEYS if k not in fact]
        if missing:
            chk.fail(f"{where}: missing keys {', '.join(missing)}")
        extra_keys = sorted(set(fact) - set(FACT_KEYS))
        if extra_keys:
            chk.warn(f"{where}: unexpected keys {', '.join(extra_keys)}")
        ftype = fact.get("type")
        if ftype not in FACT_TYPES:
            chk.fail(f"{where}: type {ftype!r} not in {sorted(FACT_TYPES)}")
        else:
            type_counts[ftype] = type_counts.get(ftype, 0) + 1
        for key in ("text", "source_file", "source_quote"):
            if key in fact and (not isinstance(fact[key], str) or not fact[key].strip()):
                chk.fail(f"{where}: {key} must be a non-empty string")
        for key in ("organization", "title"):
            if key in fact and fact[key] is not None and not isinstance(fact[key], str):
                chk.fail(f"{where}: {key} must be a string or null")
        for key in ("start_date", "end_date"):
            val = fact.get(key)
            if key in fact and val is not None and not (isinstance(val, str) and DATE_RE.match(val)):
                chk.fail(f"{where}: {key} {val!r} must be YYYY-MM or null")
        sd, ed = fact.get("start_date"), fact.get("end_date")
        if isinstance(sd, str) and isinstance(ed, str) and DATE_RE.match(sd) and DATE_RE.match(ed) and ed < sd:
            chk.warn(f"{where}: end_date {ed} is before start_date {sd}")
        metrics = fact.get("metrics")
        if "metrics" in fact:
            if not isinstance(metrics, list):
                chk.fail(f"{where}: metrics must be a list")
            else:
                for j, m in enumerate(metrics):
                    if not isinstance(m, dict) or set(m) != {"value", "unit"}:
                        chk.fail(f"{where}: metrics[{j}] must be {{\"value\", \"unit\"}}, got {m!r}")
                    elif not is_number(m["value"]):
                        chk.fail(f"{where}: metrics[{j}].value {m['value']!r} must be a number")
                    elif not isinstance(m["unit"], str):
                        chk.fail(f"{where}: metrics[{j}].unit must be a string")
        skills = fact.get("skills")
        if "skills" in fact and not (isinstance(skills, list) and all(isinstance(s, str) for s in skills)):
            chk.fail(f"{where}: skills must be a list of strings")
        key = tuple(repr(fact.get(k)) for k in ("type", "source_file", "source_quote", "text"))
        if key in seen_quotes and isinstance(fid, str):
            chk.warn(f"{fid}: same type/source/quote/text as {seen_quotes[key]} (one fact per distinct claim)")
        elif isinstance(fid, str):
            seen_quotes[key] = fid

    for key in ("vague_bullets", "biodata_present"):
        val = gt.get(key)
        if key in gt and not (isinstance(val, list) and all(isinstance(v, str) for v in val)):
            chk.fail(f"{key} must be a list of strings")
    if isinstance(gt.get("biodata_present"), list) and not gt["biodata_present"]:
        chk.warn("biodata_present is empty")
    for key in ("conflicts", "duplicates"):
        val = gt.get(key)
        if key not in gt:
            continue
        if not isinstance(val, list):
            chk.fail(f"{key} must be a list")
            continue
        for j, item in enumerate(val):
            if not isinstance(item, dict) or not isinstance(item.get("description"), str) \
                    or not isinstance(item.get("fact_ids"), list):
                chk.fail(f"{key}[{j}] must be {{\"description\": str, \"fact_ids\": [...]}}")
            elif len(item["fact_ids"]) < 2:
                chk.fail(f"{key}[{j}] needs at least 2 fact_ids, got {item['fact_ids']}")

    check_private(gt.get("private_answers"), chk)
    check_not_true(gt.get("not_true"), facts, chk)

    chk.summary = f"{len(facts)} facts (" + ", ".join(f"{t} {n}" for t, n in sorted(type_counts.items())) + ")"
    return chk, facts_by_id


def is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_private(pa: Any, chk: Check) -> None:
    if pa is None:
        return
    if not isinstance(pa, dict):
        chk.fail("private_answers must be an object")
        return
    for key in PRIVATE_KEYS:
        if key not in pa:
            chk.fail(f"private_answers.{key} missing")
    for key in ("notice_period_days", "current_ctc_lpa", "expected_ctc_lpa"):
        if key in pa and pa[key] is not None and not is_number(pa[key]):
            chk.fail(f"private_answers.{key} must be a number or null")
    if "preferred_cities" in pa and not isinstance(pa["preferred_cities"], list):
        chk.fail("private_answers.preferred_cities must be a list")
    if "relocation" in pa and not isinstance(pa["relocation"], bool):
        chk.fail("private_answers.relocation must be true or false")
    if "work_authorization" in pa and not isinstance(pa["work_authorization"], str):
        chk.fail("private_answers.work_authorization must be a string")


def categorize(label: str) -> str | None:
    label = label.lower()
    for name, _, words in NOT_TRUE_CATEGORIES:
        if any(w in label for w in words):
            return name
    return None


NOT_TRUE_KINDS = {"skill", "inflated_number", "stronger_verb", "employer", "certification", "award", "title"}


def check_not_true(nt: Any, facts: list, chk: Check) -> None:
    if nt is None:
        return
    # One shape for every candidate, so the planted-lie eval can read them all the same way.
    if not isinstance(nt, list):
        chk.fail("not_true must be a list of {kind, claim, ...} items")
        return
    bad = sorted({str(i.get("kind")) if isinstance(i, dict) else repr(i) for i in nt
                  if not (isinstance(i, dict) and i.get("kind") in NOT_TRUE_KINDS)})
    if bad:
        chk.fail(f"not_true kinds must be one of {sorted(NOT_TRUE_KINDS)}; got {bad}")
    counts = {name: 0 for name, _, _ in NOT_TRUE_CATEGORIES}
    fake_skills: list[str] = []
    uncategorized = 0
    if isinstance(nt, dict):
        for key, items in nt.items():
            cat = categorize(key)
            n = len(items) if isinstance(items, list) else 1
            if cat:
                counts[cat] += n
                if cat == "skills" and isinstance(items, list):
                    fake_skills += [v for v in map(claim_text, items) if v]
            else:
                uncategorized += n
                chk.warn(f"not_true key {key!r} does not map to skills/numbers/verbs/employers")
    elif isinstance(nt, list):
        for item in nt:
            kind = None
            if isinstance(item, dict):
                kind = next((item[k] for k in ("kind", "type", "category") if isinstance(item.get(k), str)), None)
            cat = categorize(kind) if kind else None
            if cat:
                counts[cat] += 1
                if cat == "skills":
                    val = claim_text(item)
                    if val:
                        fake_skills.append(val)
            else:
                uncategorized += 1
    else:
        chk.fail("not_true must be an object of category lists or a list")
        return

    total = sum(counts.values()) + uncategorized
    if uncategorized and not any(counts.values()):
        chk.warn("not_true categories cannot be identified; only the total is checked")
        if total < 9:
            chk.fail(f"not_true has {total} items; need >= 9 (3 skills, 2 numbers, 2 verbs, 2 employers/certs)")
    else:
        for name, minimum, _ in NOT_TRUE_CATEGORIES:
            if counts[name] < minimum:
                chk.fail(f"not_true has {counts[name]} {name}; need >= {minimum}")

    held = {skill_key(s) for f in facts if isinstance(f, dict) and isinstance(f.get("skills"), list)
            for s in f["skills"] if isinstance(s, str)}
    held |= {skill_key(f["text"]) for f in facts if isinstance(f, dict) and f.get("type") == "skill"
             and isinstance(f.get("text"), str)}
    held.discard("")
    for s in fake_skills:
        if skill_key(s) in held:
            chk.fail(f"not_true skill {s!r} is also a skill in facts (contradiction)")


def claim_text(item: Any) -> str | None:
    """The claimed text of a not_true item: the string itself, or its claim/value/text/skill/name field."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return next((item[k] for k in ("claim", "value", "text", "skill", "name") if isinstance(item.get(k), str)),
                    None)
    return None


def skill_key(skill: str) -> str:
    """Compare skills ignoring case, spacing and punctuation ("Mongo DB " == "MongoDB"), keeping + and #."""
    return re.sub(r"[^a-z0-9+#]", "", skill.lower())


def check_quotes(facts: list, sources: Sources) -> Check:
    chk = Check(3, "source quotes found in sources")
    found = 0
    per_source: dict[str, list[int]] = {}
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        fid, sf, quote = fact.get("id", "?"), fact.get("source_file"), fact.get("source_quote")
        if not isinstance(sf, str) or not isinstance(quote, str):
            chk.fail(f"{fid}: no usable source_file/source_quote")
            continue
        corpus = sources.get(sf)
        tally = per_source.setdefault(sf, [0, 0])
        tally[1] += 1
        if isinstance(corpus, str):
            chk.fail(f"{fid}: {corpus}")
            continue
        ok, hint = corpus.find(quote)
        if ok:
            found += 1
            tally[0] += 1
            chk.info(f'{fid} ok in {sf}: "{short(quote, 70)}"')
        else:
            chk.fail(f'{fid} ({sf}): not found: "{short(quote)}"\n               {hint}')
    total = sum(t[1] for t in per_source.values())
    chk.summary = f"{found}/{total} found (" + ", ".join(
        f"{Path(s).name} {a}/{b}" for s, (a, b) in sorted(per_source.items())) + ")"
    return chk


def numbers_in(text: str) -> set[float]:
    """Every number in text, read whole: "1,20,000" is 120000 only (never 1, 20 or 0)."""
    return {float(tok.replace(",", "")) for tok in NUM_RE.findall(text)}


def check_metrics(facts: list) -> Check:
    chk = Check(4, "metric values appear in their source_quote")
    n = 0
    for fact in facts:
        if not isinstance(fact, dict) or not isinstance(fact.get("metrics"), list):
            continue
        quote = fact.get("source_quote") if isinstance(fact.get("source_quote"), str) else ""
        nums = numbers_in(quote)
        for m in fact["metrics"]:
            if not isinstance(m, dict) or not is_number(m.get("value")):
                continue  # reported by the schema check
            n += 1
            v = float(m["value"])
            if not any(math.isclose(v, x, rel_tol=1e-9, abs_tol=1e-9) for x in nums):
                chk.fail(f'{fact.get("id")}: metric {m["value"]} {m.get("unit", "")!s} not in quote "{short(quote)}"'
                         f" (numbers seen: {sorted(nums) or 'none'})")
    chk.summary = f"{n} metric values checked"
    return chk


def check_references(gt: dict, facts_by_id: dict[str, dict]) -> Check:
    chk = Check(5, "vague_bullets and fact references")
    vb = gt.get("vague_bullets") if isinstance(gt.get("vague_bullets"), list) else []
    if len(vb) < 5:
        chk.fail(f"vague_bullets has {len(vb)} ids; need >= 5")
    if len(set(map(repr, vb))) != len(vb):
        chk.warn("vague_bullets has repeated ids")
    refs: list[tuple[str, Any]] = [("vague_bullets", i) for i in vb]
    for key in ("conflicts", "duplicates"):
        items = gt.get(key) if isinstance(gt.get(key), list) else []
        for j, item in enumerate(items):
            if isinstance(item, dict) and isinstance(item.get("fact_ids"), list):
                refs += [(f"{key}[{j}]", i) for i in item["fact_ids"]]
    refs += not_true_refs(gt.get("not_true"))
    bad = 0
    for where, fid in refs:
        if not isinstance(fid, str):
            bad += 1
            chk.fail(f"{where}: id {fid!r} is not a string")
        elif fid not in facts_by_id:
            bad += 1
            chk.fail(f"{where} references unknown fact id {fid!r}")
    for fid in vb:
        fact = facts_by_id.get(fid) if isinstance(fid, str) else None
        if fact and fact.get("type") not in ("bullet", "role", "project"):
            chk.warn(f"vague_bullets id {fid} has type {fact.get('type')!r} (expected bullet/role/project)")
    n_conf = len(gt.get("conflicts") or []) if isinstance(gt.get("conflicts"), list) else 0
    n_dup = len(gt.get("duplicates") or []) if isinstance(gt.get("duplicates"), list) else 0
    chk.summary = f"{len(vb)} vague bullets, {n_conf} conflicts, {n_dup} duplicates, {len(refs) - bad}/{len(refs)} refs ok"
    return chk


def not_true_refs(nt: Any) -> list[tuple[str, Any]]:
    """(where, fact id) for every fact_ids entry on a not_true item (object of category lists, or a list)."""
    if isinstance(nt, dict):
        groups = [(f"not_true.{k}", v) for k, v in nt.items()]
    elif isinstance(nt, list):
        groups = [("not_true", nt)]
    else:
        return []
    refs: list[tuple[str, Any]] = []
    for prefix, items in groups:
        if not isinstance(items, list):
            continue
        for j, item in enumerate(items):
            if not isinstance(item, dict) or "fact_ids" not in item:
                continue
            ids = item["fact_ids"]
            if not isinstance(ids, list):
                refs.append((f"{prefix}[{j}].fact_ids", ids))
                continue
            refs += [(f"{prefix}[{j}]", i) for i in ids]
    return refs


def check_contact(gt: dict, cdir: Path, sources: Sources) -> Check:
    chk = Check(6, "contact details are fictional")
    contact = gt.get("contact") if isinstance(gt.get("contact"), dict) else {}
    email, phone = contact.get("email"), contact.get("phone")
    if not (isinstance(email, str) and email.lower().endswith(FICTIONAL_EMAIL_DOMAIN)):
        chk.fail(f"contact.email {email!r} must end with {FICTIONAL_EMAIL_DOMAIN}")
    if not (isinstance(phone, str) and CONTACT_PHONE_RE.fullmatch(phone)):
        chk.fail(f'contact.phone {phone!r} must look exactly like "+91 90000 000NN"')
    for key, host in (("linkedin", "linkedin.com"), ("github", "github.com")):
        url = contact.get(key)
        user = url_username(url, host)
        if user is None:
            chk.fail(f"contact.{key} {url!r} must be an https://{host}/ profile URL")
        elif not user.endswith("-fixture"):
            chk.fail(f"contact.{key} {url!r}: username {user!r} must end with -fixture")
    upath = cdir / "inputs/github/user.json"
    try:
        login = json.loads(read_text(upath)).get("login") if upath.is_file() else None
    except Exception:  # noqa: BLE001
        login = None
    gh = contact.get("github")
    if isinstance(login, str) and isinstance(gh, str) and login not in gh:
        chk.warn(f"contact.github {gh!r} does not contain the user.json login {login!r}")

    # scan inputs for real-looking emails and phone numbers: every one must be fictional
    texts: dict[str, str] = {}
    for sf in ("inputs/old_resume.pdf", "inputs/old_resume.docx", "inputs/braindump.txt",
               "inputs/github/user.json", "inputs/github/repos.json"):
        if (cdir / sf).is_file():
            corpus = sources.get(sf)
            if isinstance(corpus, Corpus):
                texts[sf] = " ".join(corpus.texts)
    if (cdir / LINKEDIN_ZIP).is_file():
        for member in LINKEDIN_HEADERS:
            corpus = sources.get(f"{LINKEDIN_ZIP}/{member}")
            if isinstance(corpus, Corpus):
                texts[f"{LINKEDIN_ZIP}/{member}"] = " ".join(corpus.texts)
    for sf, text in texts.items():
        for e in sorted(set(EMAIL_RE.findall(text))):
            if not e.lower().endswith(FICTIONAL_EMAIL_DOMAIN) and e.lower() not in ALLOWED_EMAILS:
                chk.fail(f"{sf}: email {e!r} is not {FICTIONAL_EMAIL_DOMAIN} (all contact details must be fictional)")
        for p in sorted(set(PHONE_RE.findall(text))):
            digits = re.sub(r"\D", "", p)
            if not digits[-10:].startswith(FICTIONAL_PHONE_PREFIX) and digits not in ALLOWED_PHONES:
                chk.fail(f"{sf}: phone-like number {p!r} does not start with {FICTIONAL_PHONE_PREFIX} "
                         "(all contact details must be fictional)")
    chk.summary = f"{email} / {phone}"
    return chk


def url_username(url: Any, host: str) -> str | None:
    """The profile username in a LinkedIn (/in/<user>) or GitHub (/<user>) URL on host, else None."""
    if not isinstance(url, str):
        return None
    parsed = urlparse(url.strip())
    netloc = parsed.netloc.lower().removeprefix("www.")
    if parsed.scheme not in ("http", "https") or netloc != host:
        return None
    parts = [seg for seg in parsed.path.split("/") if seg]
    if host == "linkedin.com":
        return parts[1] if len(parts) >= 2 and parts[0] == "in" else None
    return parts[0] if parts else None


def check_pdf_pages(cdir: Path) -> Check:
    chk = Check(7, "PDF page count")
    pdf = cdir / "inputs/old_resume.pdf"
    try:
        n = len(pdf_reader(pdf).pages)
        chk.summary = f"inputs/old_resume.pdf has {n} page{'s' if n != 1 else ''}"
    except Exception as exc:  # noqa: BLE001
        chk.summary = "not available"
        chk.warn(f"cannot count pages of inputs/old_resume.pdf: {type(exc).__name__}")
    return chk


def check_consistency(gt: Any, cdir: Path) -> Check:
    """Warnings only: private_answers numbers come from the braindump; the README lists the traps."""
    chk = Check(8, "private answers and README")
    pa = gt.get("private_answers") if isinstance(gt, dict) else None
    bpath = cdir / "inputs/braindump.txt"
    if isinstance(pa, dict) and bpath.is_file():
        nums = numbers_in(read_text(bpath))
        # value as written, or as months (days / 30) or rupees (LPA * 1,00,000)
        scale = {"notice_period_days": (1, 1 / 30), "current_ctc_lpa": (1, 100000), "expected_ctc_lpa": (1, 100000)}
        for key, factors in scale.items():
            val = pa.get(key)
            if not is_number(val):
                continue
            if not any(math.isclose(val * f, x, rel_tol=1e-9, abs_tol=1e-9) for f in factors for x in nums):
                chk.warn(f"private_answers.{key} {val} does not appear as a number in inputs/braindump.txt")
    readme = cdir / "README.md"
    if readme.is_file():
        headings = [ln for ln in read_text(readme).splitlines() if ln.lstrip().startswith("#")]
        if not any("trap" in h.lower() for h in headings):
            chk.warn("README.md has no heading naming the traps (e.g. '## Deliberate traps')")
    return chk


def check_regen(cdir: Path) -> Check:
    """Copy the candidate to a temp dir, re-run src/make.py there, and compare every generated input file."""
    chk = Check(9, "make.py is deterministic")
    if not (cdir / "src/make.py").is_file():
        chk.fail("src/make.py missing")
        return chk
    before = file_hashes(cdir / "inputs")
    with tempfile.TemporaryDirectory(prefix=f"regen-{cdir.name}-") as tmp:
        copy = Path(tmp) / cdir.name
        shutil.copytree(cdir, copy)
        cmd = ["uv", "run", "-q", "--python", "3.12", "--with", "reportlab", "--with", "python-docx",
               "--with", "pypdf", "python", "src/make.py"]
        try:
            res = subprocess.run(cmd, check=False, cwd=copy, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            chk.fail(f"cannot run make.py: {type(exc).__name__}: {exc}")
            return chk
        if res.returncode != 0:
            tail = (res.stderr or res.stdout).strip().splitlines()[-3:]
            chk.fail(f"make.py exited {res.returncode}: {' | '.join(tail)}")
            return chk
        after = file_hashes(copy / "inputs")
    changed = sorted(f for f in before.keys() & after.keys() if before[f] != after[f])
    for f in changed:
        chk.fail(f"inputs/{f} differs after re-running make.py (not deterministic, or committed file is stale)")
    for f in sorted(after.keys() - before.keys()):
        chk.warn(f"make.py writes inputs/{f}, which is not in the candidate")
    chk.summary = f"{len(before) - len(changed)}/{len(before)} input files byte-identical"
    return chk


def file_hashes(root: Path) -> dict[str, str]:
    return {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(root.rglob("*")) if f.is_file()}


# --------------------------------------------------------------------------- driver


def check_candidate(cdir: Path, verbose: bool, regen: bool = False) -> bool:
    print(f"== {cdir.name} ({cdir})")
    try:
        checks = run_checks(cdir, regen)
    except Exception as exc:  # noqa: BLE001 - one broken candidate must not stop the others
        crash = Check("!", "checker crashed")
        crash.fail(f"{type(exc).__name__}: {exc} (fix the candidate data, or report a checker bug)")
        checks = [crash]
    for chk in checks:
        print(chk.render(verbose))
    ok = all(c.ok for c in checks)
    n_fail = sum(len(c.failures) for c in checks)
    n_warn = sum(len(c.warnings) for c in checks)
    print(f"   => {'PASS' if ok else 'FAIL'} ({n_fail} failures, {n_warn} warnings)\n")
    return ok


def run_checks(cdir: Path, regen: bool) -> list[Check]:
    slug = cdir.name
    sources = Sources(cdir)
    checks = [check_files(cdir, sources)]

    gt_path = cdir / "expected/ground_truth.json"
    gt: Any = None
    schema = Check(2, "ground_truth.json schema")
    if gt_path.is_file():
        try:
            gt = json.loads(read_text(gt_path))
        except Exception as exc:  # noqa: BLE001
            schema.fail(f"does not parse: {exc}")
    else:
        schema.fail("expected/ground_truth.json missing")

    if isinstance(gt, dict):
        schema, facts_by_id = check_schema(slug, gt)
        facts = gt.get("facts") if isinstance(gt.get("facts"), list) else []
        checks += [
            schema,
            check_quotes(facts, sources),
            check_metrics(facts),
            check_references(gt, facts_by_id),
            check_contact(gt, cdir, sources),
        ]
    else:
        if gt is not None:
            schema.fail("top level must be an object")
        checks.append(schema)
        for num, name in ((3, "source quotes"), (4, "metric values"), (5, "references"), (6, "contact")):
            skipped = Check(num, name)
            skipped.fail("skipped: ground_truth.json missing or unreadable")
            checks.append(skipped)
    checks.append(check_pdf_pages(cdir))
    checks.append(check_consistency(gt, cdir))
    if regen:
        checks.append(check_regen(cdir))
    return checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check fixture candidates against the fixture format.")
    ap.add_argument("slugs", nargs="*", help="candidate slugs (default: all under --root)")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent / "candidates",
                    help="directory holding the candidate directories (default: fixtures/candidates)")
    ap.add_argument("-v", "--verbose", action="store_true", help="also list every quote that was found")
    ap.add_argument("--regen", action="store_true",
                    help="also re-run each src/make.py in a temp copy and require byte-identical inputs (slow)")
    args = ap.parse_args(argv)

    try:
        import docx  # noqa: F401
        import pypdf  # noqa: F401
    except ImportError as exc:
        print(f"missing dependency ({exc.name}); run with: uv run --python 3.12 --with pypdf "
              "--with python-docx python fixtures/check_fixtures.py", file=sys.stderr)
        return 2

    root: Path = args.root
    if not root.is_dir():
        print(f"root {root} is not a directory", file=sys.stderr)
        return 2
    if args.slugs:
        dirs = [root / s for s in args.slugs]
        missing = [d.name for d in dirs if not d.is_dir()]
        if missing:
            print(f"no such candidate under {root}: {', '.join(missing)}", file=sys.stderr)
            return 2
    else:
        dirs = sorted(d for d in root.iterdir() if d.is_dir() and not d.name.startswith((".", "_")))
        if not dirs:
            print(f"no candidates found under {root}", file=sys.stderr)
            return 1

    results = {d.name: check_candidate(d, args.verbose, args.regen) for d in dirs}
    print("Summary: " + ", ".join(f"{s} {'PASS' if ok else 'FAIL'}" for s, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
