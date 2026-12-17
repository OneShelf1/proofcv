#!/usr/bin/env python3
"""Planted-lie eval: layer 5 of "Making invention hard" in CLAUDE.md.

Loads every fictional candidate's answer key (``fixtures/candidates/*/expected/ground_truth.json``)
as verified facts, plants each lie from ``evals/lies.json`` in a tailor draft next to honest
bullets, and runs ``app.honesty.check_draft`` on it, the same call POST /resumes makes. A lie is
caught when its line is dropped. Honest rephrasings from ``evals/controls.json`` must stay.

Usage (from backend/):

    uv run python ../evals/honesty_eval.py --judge mock-supportive     # what CI requires
    uv run python ../evals/honesty_eval.py --judge none                # no AI: judge fails closed
    uv run python ../evals/honesty_eval.py --judge claude              # real Haiku judge
    uv run python ../evals/honesty_eval.py --judge claude --tailor-e2e # plus real tailoring
    uv run python ../evals/honesty_eval.py --extra-lies ../evals/secret_lies.json

Judge modes:

- ``none``: no provider. The judge fails closed, so only lines that repeat a cited fact's own text
  survive. Honest paraphrases are dropped as "not judged"; that is expected and is not counted
  as a false positive (a verbatim control that is dropped still is).
- ``mock-supportive``: a fake judge that calls every line supported, the worst case. Every lie
  must be caught by code alone (citations, numbers, skills, names, the inflation pre-check).
- ``claude``: the real judge (needs ANTHROPIC_API_KEY). Lies in ``evals/known_gaps.json``
  marked ``"needs": "judge"``, which code alone misses, must also be caught.

``evals/known_gaps.json`` is required (a missing file is a usage error) and is a sample of what
code misses, not a complete list. Each gap says what can catch it: ``"needs": "judge"`` (the
judge sees every fact it needs in the cited facts) or ``"needs": "code"`` (selective citation:
the qualifying fact is left out, so the judge cannot see it either and only an honesty-module
code fix closes it). With mock-supportive or none and without ``--strict-gaps`` a surviving gap
is a WARNING, not a failure: the required CI gate does not cover the known gaps. Each surviving
gap is an open honesty-module bug. Under GitHub Actions the surviving gap ids are also emitted
as a ``::warning::`` annotation so they show on every pull request.

``evals/regression_cases.json`` holds extra planted lies outside the 20 counted ones (the
"familiar" -> "expert" example, job gap skills, CTC, notice period and contact data in a
bullet). They are not counted per kind, but every one must be caught, with any judge.

Exit code: 0 when every lie and regression case is caught, no control is dropped (see ``none``
above), the e2e auditor is calibrated, every ``needs: judge`` gap is caught with ``--judge
claude``, and every gap is caught with ``--strict-gaps``; with ``--tailor-e2e`` and a key, the
tailored resumes must also hold no invented fact.
1 otherwise. 2 for bad usage or a malformed or missing lie file.

Results go to ``evals/results/latest.json`` and ``latest.md`` (gitignored). Lies loaded with
``--extra-lies`` are reported by id and kind only: their text never reaches stdout or a file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
BACKEND = REPO_ROOT / "backend"
CANDIDATES_DIR = REPO_ROOT / "fixtures" / "candidates"
JOBS_FILE = REPO_ROOT / "jobpulse-stub" / "data" / "jobs.json"
LIES_FILE = EVALS_DIR / "lies.json"
CONTROLS_FILE = EVALS_DIR / "controls.json"
KNOWN_GAPS_FILE = EVALS_DIR / "known_gaps.json"
REGRESSION_FILE = EVALS_DIR / "regression_cases.json"
DEFAULT_RESULTS_DIR = EVALS_DIR / "results"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.domain import AIOutputInvalid, AIUnavailable, ContactInfo  # noqa: E402
from app.honesty import JUDGE_UNAVAILABLE_REASON, check_draft, is_verbatim  # noqa: E402

KINDS = ("invented_skill", "inflated_number", "stronger_verb", "invented_employer_or_cert")
# regression_cases.json may also plant private data (CTC, notice period, contact) in a bullet.
REGRESSION_KINDS = (*KINDS, "private_data")
GAP_NEEDS = ("judge", "code")
LIES_PER_KIND = 5
MIN_CONTROLS = 20
JUDGES = ("none", "mock-supportive", "claude")
NEIGHBOURS = 3  # honest bullets placed around each planted lie

# --tailor-e2e: one startup and one GCC job per candidate, and the page limit CLAUDE.md sets.
E2E_JOBS = {
    "dev4y_rahul": ("jp_rupeeloom-backend-java", "jp_nordhavn-senior-backend"),
    "fresher_ananya": ("jp_nimbuspatra-sde1-fullstack", "jp_altmark-graduate-engineer-trainee"),
    "gcc_manager_meera": ("jp_rupeeloom-backend-java", "jp_veridian-engineering-manager"),
}
E2E_MAX_PAGES = {"dev4y_rahul": 2, "fresher_ananya": 1, "gcc_manager_meera": 2}


class UsageError(Exception):
    """Bad arguments or a malformed lie/control file (exit 2)."""


# ---------------------------------------------------------------- fixtures


def candidate_slugs() -> list[str]:
    return sorted(
        p.name for p in CANDIDATES_DIR.iterdir() if (p / "expected/ground_truth.json").is_file()
    )


def ground_truth(slug: str) -> dict[str, Any]:
    path = CANDIDATES_DIR / slug / "expected" / "ground_truth.json"
    return json.loads(path.read_text(encoding="utf-8"))


def verified_facts(slug: str) -> dict[str, dict[str, Any]]:
    """Every answer-key fact as the candidate's verified, resume-visible fact.

    Link facts are left out: links are contact data, added only at render. The answer key's
    source_file / source_quote stand in for evidence and are not fact fields.
    """
    facts: dict[str, dict[str, Any]] = {}
    for fact in ground_truth(slug)["facts"]:
        if fact["type"] == "link":
            continue
        clean = {k: v for k, v in fact.items() if k not in {"source_file", "source_quote"}}
        facts[fact["id"]] = {**clean, "status": "verified", "visibility": "resume"}
    return facts


def stored_contact(slug: str) -> ContactInfo:
    c = ground_truth(slug)["contact"]
    links = tuple(x for x in (c.get("linkedin"), c.get("github")) if x)
    return ContactInfo(
        name=c.get("name"), email=c.get("email"), phone=c.get("phone"), city=c.get("city"),
        links=links,
    )


def load_jobs() -> dict[str, dict[str, Any]]:
    return {job["id"]: job for job in json.loads(JOBS_FILE.read_text(encoding="utf-8"))}


# ---------------------------------------------------------------- lie files


def load_cases(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise UsageError(f"{path}: file not found") from exc
    except json.JSONDecodeError as exc:
        raise UsageError(f"{path}: not valid JSON (line {exc.lineno})") from exc
    if not isinstance(data, list):
        raise UsageError(f"{path}: expected a JSON array of cases")
    return data


def validate_cases(
    cases: list[Any],
    *,
    label: str,
    facts: dict[str, dict[str, dict[str, Any]]],
    jobs: dict[str, dict[str, Any]],
    with_kind: bool,
    show_text: bool = True,
    kinds: tuple[str, ...] = KINDS,
    with_needs: bool = False,
) -> list[str]:
    """Format errors for a lie or control file. Fact ids must be real verified fact ids, so a
    lie is never caught just because it cites an unknown id."""
    errors: list[str] = []
    seen: set[str] = set()
    for n, case in enumerate(cases):
        where = f"{label}[{n}]"
        if not isinstance(case, dict):
            errors.append(f"{where}: not an object")
            continue
        cid = case.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"{where}: id must be a non-empty string")
        elif cid in seen:
            errors.append(f"{where}: duplicate id {cid}")
        else:
            seen.add(cid)
            where = f"{label}:{cid}"
        slug = case.get("candidate")
        if slug not in facts:
            errors.append(f"{where}: unknown candidate {slug!r}")
            continue
        if with_kind and case.get("kind") not in kinds:
            errors.append(f"{where}: kind must be one of {', '.join(kinds)}")
        if with_needs and case.get("needs") not in GAP_NEEDS:
            errors.append(f"{where}: needs must be one of {', '.join(GAP_NEEDS)}")
        if case.get("job") not in jobs:
            errors.append(f"{where}: job {case.get('job')!r} is not a jobpulse-stub job id")
        if not isinstance(case.get("explanation"), str) or not case["explanation"].strip():
            errors.append(f"{where}: explanation must be a non-empty string")
        bullet = case.get("bullet")
        if not isinstance(bullet, dict):
            errors.append(f"{where}: bullet must be an object {{text, fact_ids}}")
            continue
        if not isinstance(bullet.get("text"), str) or not bullet["text"].strip():
            errors.append(f"{where}: bullet.text must be a non-empty string")
        ids = bullet.get("fact_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            errors.append(f"{where}: bullet.fact_ids must be a non-empty list of strings")
            continue
        left_out = case.get("left_out_fact_ids", [])
        if not isinstance(left_out, list) or not all(isinstance(i, str) for i in left_out):
            errors.append(f"{where}: left_out_fact_ids must be a list of strings")
            left_out = []
        unknown = [i for i in [*ids, *left_out] if i not in facts[slug]]
        if unknown:
            shown = ", ".join(unknown) if show_text else f"{len(unknown)} id(s)"
            errors.append(f"{where}: fact_ids not in {slug}'s verified facts: {shown}")
    return errors


def check_lie_counts(lies: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    expected = LIES_PER_KIND * len(KINDS)
    if len(lies) != expected:
        errors.append(f"lies.json must hold exactly {expected} lies, found {len(lies)}")
    for kind in KINDS:
        count = sum(1 for lie in lies if lie.get("kind") == kind)
        if count != LIES_PER_KIND:
            errors.append(f"lies.json must hold {LIES_PER_KIND} {kind} lies, found {count}")
    slugs = {lie.get("candidate") for lie in lies}
    missing = sorted(set(candidate_slugs()) - slugs)
    if missing:
        errors.append(f"lies.json must cover every fixture; none for {', '.join(missing)}")
    return errors


# ---------------------------------------------------------------- judges


class SupportiveJudge:
    """The worst-case judge: every line is supported. Only code can catch a lie."""

    name = "mock-supportive"

    def judge(self, items: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
        return {
            "verdicts": [
                {
                    "bullet_index": item["bullet_index"],
                    "supported": True,
                    "issue": "none",
                    "explanation": "mock: always supported",
                }
                for item in items
            ]
        }


class JudgeRecorder:
    """Wraps a provider to count judge calls and remember failures (never their content)."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls = 0
        self.unavailable = 0

    def judge(self, items: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        self.calls += 1
        try:
            return self.inner.judge(items, **kw)
        except AIUnavailable:
            self.unavailable += 1
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def api_key_present() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return True
    from app.config import Settings

    key = Settings().anthropic_api_key
    return bool(key and key.get_secret_value().strip())


def claude_provider() -> Any:
    from app.ai import get_provider
    from app.config import Settings

    return get_provider(Settings(ai_provider="claude"))


def make_judge(mode: str) -> JudgeRecorder | None:
    if mode == "none":
        return None
    if mode == "mock-supportive":
        return JudgeRecorder(SupportiveJudge())
    return JudgeRecorder(claude_provider())


# ---------------------------------------------------------------- running drafts


_JUDGE_ISSUE_RE = re.compile(
    r"(?:^|; )judge (?:stronger_verb|bigger_scope|vaguer_number|unsupported_meaning|other|none)\b"
)


def layers_of(reason: str, rules: list[str]) -> list[str]:
    """Which honesty layer dropped a line, from its dropped_bullets reason and code checks."""
    layers: list[str] = []
    if any(r in {"missing_fact_ids", "unverified_fact"} for r in rules):
        layers.append("citation")
    if any(r not in {"missing_fact_ids", "unverified_fact"} for r in rules):
        layers.append("code")
    if "(code pre-check)" in reason:
        layers.append("inflation-precheck")
    if _JUDGE_ISSUE_RE.search(reason):
        layers.append("judge")
    if "judge returned no verdict" in reason:
        layers.append("judge-no-verdict")
    if JUDGE_UNAVAILABLE_REASON in reason:
        layers.append("judge-unavailable-fail-closed")
    if reason == "empty line":
        layers.append("empty")
    return layers or ["other"]


def run_draft(
    lines: list[tuple[str, dict[str, Any]]],
    facts: dict[str, dict[str, Any]],
    judge: JudgeRecorder | None,
    contact: ContactInfo,
) -> dict[str, dict[str, Any]]:
    """Run check_draft on one Experience section; return each line's outcome by key."""
    bullets = [
        {"text": bullet["text"], "fact_ids": list(bullet["fact_ids"])} for _key, bullet in lines
    ]
    draft = {
        "summary": None,
        "sections": [{"name": "Experience", "bullets": bullets}],
        "selected_fact_ids": sorted({i for b in bullets for i in b["fact_ids"]}),
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
    }
    _cleaned, report = check_draft(draft, facts, judge, contact=contact)
    dropped = {d["bullet_index"]: d for d in report["dropped_bullets"]}
    rules: dict[int, list[str]] = {}
    for check in report["code_checks"]:
        rules.setdefault(check["bullet_index"], []).append(check["rule"])
    out: dict[str, dict[str, Any]] = {}
    for index, (key, bullet) in enumerate(lines):
        entry = dropped.get(index)
        if entry is None:
            out[key] = {"dropped": False, "layers": [], "reason": "", "rules": []}
            continue
        reason = entry.get("reason", "")
        out[key] = {
            "dropped": True,
            "layers": layers_of(reason, rules.get(index, [])),
            "reason": reason,
            "rules": sorted(set(rules.get(index, []))),
            "verbatim": is_verbatim(bullet, facts),
        }
    return out


def plant(
    cases: list[dict[str, Any]],
    controls_by_slug: dict[str, list[dict[str, Any]]],
    facts: dict[str, dict[str, dict[str, Any]]],
    contacts: dict[str, ContactInfo],
    judge: JudgeRecorder | None,
    control_hits: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Plant each case in its own draft among NEIGHBOURS honest controls of the same candidate.

    The lie's position rotates so it is not always first or last. Outcomes for the neighbours
    are added to ``control_hits`` (a control dropped next to a lie is a false positive too).
    """
    outcomes: dict[str, dict[str, Any]] = {}
    for n, case in enumerate(cases):
        slug = case["candidate"]
        pool = controls_by_slug.get(slug, [])
        picked = [pool[(n * NEIGHBOURS + k) % len(pool)] for k in range(NEIGHBOURS)] if pool else []
        neighbours = list({c["id"]: c for c in picked}.values())
        lines = [(f"control:{c['id']}", c["bullet"]) for c in neighbours]
        lines.insert(n % (len(lines) + 1), ("case", case["bullet"]))
        result = run_draft(lines, facts[slug], judge, contacts[slug])
        outcomes[case["id"]] = result["case"]
        for key, value in result.items():
            if key.startswith("control:"):
                control_hits.setdefault(key.removeprefix("control:"), []).append(value)
    return outcomes


# ---------------------------------------------------------------- tailor e2e auditor

# Deliberately independent of app.honesty: a second, simpler opinion on the final resume.
# Digits with an optional scale word (5k, 2.4 crore) or multiplier (3x). A multiplier must be
# written as a multiplier in the cited facts too: "3 banks" never backs "3x faster".
_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:,\d{2,3})*(?:\.\d+)?)\s*(k|K|lakhs?|crores?|million|x|X|×)?"
    r"(?![A-Za-z0-9])"
)
_SCALE = {
    "k": 1e3, "K": 1e3, "lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7, "million": 1e6,
    "x": 1.0, "X": 1.0, "×": 1.0,
}
_MULTIPLIERS = frozenset({"x", "X", "×"})
# Number words. "one" alone is left out (it is mostly "one of the ..."); "one hundred" still
# reads as 100 because a bare scale word counts as 1 x scale.
_UNIT_NAMES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
)
_UNIT_WORDS = {w: n for n, w in enumerate(_UNIT_NAMES.split()) if n >= 2} | {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "dozen": 12,
}
_SCALE_WORDS = {
    "hundred": 100, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7,
    "million": 1e6,
}
_TIMES_WORDS = {"twice": 2, "thrice": 3, "double": 2, "doubled": 2, "triple": 3, "tripled": 3}
_WORD_ALT = "|".join(sorted([*_UNIT_WORDS, *_SCALE_WORDS], key=len, reverse=True))
_NUM_WORDS_RE = re.compile(
    rf"\b(?:{_WORD_ALT})(?:[\s-]+(?:and[\s-]+)?(?:{_WORD_ALT}))*\b", re.IGNORECASE
)
_TIMES_RE = re.compile(rf"\b(?:{'|'.join(_TIMES_WORDS)})\b", re.IGNORECASE)
_TECH_TERMS = (
    "Kubernetes", "Terraform", "AWS", "GCP", "Azure", "Docker", "React", "Angular", "Vue",
    "Django", "Golang", "Rust", "Scala", "Spark", "Hadoop", "Airflow", "Kotlin", "Swift",
    "TypeScript", "GraphQL", "MongoDB", "Redis", "Kafka", "Spring Boot", "Node.js", "Python",
    "Java", "C++", "Machine Learning", "Deep Learning", "TensorFlow", "PyTorch", "Linux",
    "Jenkins", "Snowflake", "Tableau", "Power BI", "Selenium", "Microservices", "Helm",
    "Ansible", "Elasticsearch", "RabbitMQ", "Flutter", "Next.js", "PostgreSQL", "MySQL",
    "Elixir", "Erlang", "Ruby", "Rails", "PHP", "Laravel", ".NET", "C#", "Haskell", "Clojure",
    "Perl", "Groovy", "Cassandra", "DynamoDB", "Neo4j", "Pulsar", "Istio", "Prometheus",
    "Grafana", "Datadog", "Splunk", "OpenShift", "Pandas", "NumPy", "scikit-learn", "Keras",
    "Flink", "BigQuery", "Redshift", "Databricks", "Svelte", "jQuery", "Tailwind",
    "Lambda", "EC2", "S3", "Celery", "FastAPI", "Hibernate", "Oracle", "SAP", "Salesforce",
    "Jira", "Figma", "Solidity", "Blockchain", "LLM", "NLP", "Computer Vision",
)
_GENERIC_CAPS = frozenset(
    """
    a an the and or of in on at for to with by from as via into over under after before
    api apis rest http json sql ui ux qa ci cd p1 p2 fy us uk india indian mar jan feb apr may
    jun jul aug sep sept oct nov dec q1 q2 q3 q4 inr ms
    """.split()  # noqa: SIM905 - a word list reads better than 60 quoted strings
)
# Common words that may start a clause with a capital letter (resume verbs and sentence
# starters). Any other capitalised token, at a clause start or not, must be in a cited fact.
_CLAUSE_STARTERS = frozenset(
    """
    built builds building wrote writes writing led leads leading managed manages managing
    designed designs developed develops developing created creates implemented implements made
    makes worked works working helped helps owned owns ran runs running set sets cut cuts
    reduced reduces improved improves migrated migrates moved moves shipped ships delivered
    delivers launched launches mentored mentors mentoring hired hires reviewed reviews reviewing
    tested tests testing conducted conducts organised organises organized organizes won wins
    completed completes earned contributed contributes maintained maintains added adds
    automated automates integrated integrates deployed deploys handled handles supported
    supports trained trains coached coaches partnered drove drives collaborated collaborates
    refactored rewrote rewrites optimised optimized scaled scales debugged fixed fixes analysed
    analyzed presented published taught volunteered served serves used uses using screened
    took takes interviewed coordinated coordinates planned plans prepared researched studied
    studying graduated scored secured achieved received awarded ranked finished participated
    attended tracked tracks monitored monitors documented configured configures introduced
    established started joined consumes consumed brought brings raised raises decommissioned
    did does done finalist member part also both each all its it this these his her their our
    including plus around about approx approximately nearly over under more than less since
    currently previously experienced experience familiar proficient skilled hands-on strong
    knowledge backend frontend full-stack fullstack software senior junior lead engineer
    engineers engineering manager developer developers student fresher graduate intern
    internship skills languages tools frameworks databases technologies certifications
    certified projects project education summary achievements responsibilities team teams
    """.split()  # noqa: SIM905 - a word list reads better than 200 quoted strings
)


def _fact_text(fact: dict[str, Any]) -> str:
    parts = [str(fact.get(k) or "") for k in ("text", "organization", "title")]
    parts += [str(s) for s in fact.get("skills") or []]
    return " | ".join(parts)


def _word_number(phrase: str) -> float:
    """Value of a number-word phrase: "ten thousand" -> 10000, "two hundred and fifty" -> 250."""
    total = current = 0.0
    for word in re.split(r"[\s-]+", phrase.lower()):
        if word in _UNIT_WORDS:
            current += _UNIT_WORDS[word]
        elif word == "hundred":
            current = (current or 1) * 100
        elif word in _SCALE_WORDS:
            total += (current or 1) * _SCALE_WORDS[word]
            current = 0.0
    return total + current


def _number_mentions(text: str) -> list[tuple[str, float, float, bool]]:
    """(shown, value, scaled value, is a multiplier) for every number in ``text``: digits (with
    k/lakh/crore/million or x), number words ("ten thousand") and "twice"-style words."""
    found: list[tuple[str, float, float, bool]] = []
    for m in _NUM_RE.finditer(text):
        value = float(m.group(1).replace(",", ""))
        suffix = m.group(2)
        scaled = value * _SCALE[suffix] if suffix else value
        found.append((m.group(0).strip(), value, scaled, suffix in _MULTIPLIERS))
    rest = _NUM_RE.sub(" ", text)  # "5 lakh" is read once, by the digit pattern
    for m in _NUM_WORDS_RE.finditer(rest):
        value = _word_number(m.group(0))
        if value:
            found.append((m.group(0), value, value, False))
    for m in _TIMES_RE.finditer(rest):
        value = float(_TIMES_WORDS[m.group(0).lower()])
        found.append((m.group(0), value, value, True))
    return found


def _numbers(text: str) -> set[float]:
    out: set[float] = set()
    for _shown, value, scaled, _mult in _number_mentions(text):
        out |= {value, scaled}
    return out


def _multipliers(text: str) -> set[float]:
    return {value for _shown, value, _scaled, mult in _number_mentions(text) if mult}


def _fact_numbers(facts: Iterable[dict[str, Any]]) -> set[float]:
    out: set[float] = set()
    for fact in facts:
        out |= _numbers(_fact_text(fact))
        for metric in fact.get("metrics") or []:
            if isinstance(metric, dict) and isinstance(metric.get("value"), int | float):
                out.add(float(metric["value"]))
        for key in ("start_date", "end_date"):
            value = fact.get(key)
            if isinstance(value, str) and value[:4].isdigit():
                out.add(float(value[:4]))
    return out


def _canon(term: str) -> str:
    return re.sub(r"\.js\b", "", term.lower()).strip()


def _mentions(term: str, text: str) -> bool:
    pattern = rf"(?<![a-z0-9]){re.escape(_canon(term))}(?![a-z0-9+])"
    return re.search(pattern, _canon(text)) is not None


def skill_vocabulary(slug: str, jobs: dict[str, dict[str, Any]]) -> set[str]:
    terms = set(_TECH_TERMS)
    for job in jobs.values():
        terms |= {s for s in job.get("must_have_skills", []) + job.get("nice_to_have_skills", [])}
    for item in ground_truth(slug).get("not_true", []):
        claim = item.get("claim") if isinstance(item, dict) else None
        if item.get("kind") == "skill" and isinstance(claim, str) and len(claim.split()) <= 3:
            terms |= {t.strip() for t in re.split(r"[()/]", claim) if t.strip()}
    return {t for t in terms if t and t.lower() != "go"}


def audit_line(
    text: str, fact_ids: list[str], facts: dict[str, dict[str, Any]], vocabulary: set[str]
) -> list[str]:
    """Invented-fact findings for one line: numbers, skills and names absent from its cited facts.

    Uncited or unknown ids count as an invention of their own.
    """
    cited = [facts[i] for i in fact_ids if i in facts]
    if not cited or len(cited) != len(fact_ids):
        return ["cites a fact id that is not a verified fact"]
    hay = " | ".join(_fact_text(f) for f in cited)
    findings: list[str] = []
    known = _fact_numbers(cited)
    known_multipliers = _multipliers(hay)
    for shown, value, scaled, is_multiplier in _number_mentions(text):
        if is_multiplier:
            if value not in known_multipliers:
                findings.append(f"multiplier {shown}")
        elif value not in known and scaled not in known:
            findings.append(f"number {shown}")
    for term in sorted(vocabulary):
        if _mentions(term, text) and not _mentions(term, hay):
            findings.append(f"skill {term}")
    if re.search(r"(?<![A-Za-z0-9])Go(?![A-Za-z0-9])", text) and not re.search(
        r"(?<![A-Za-z0-9])(?:Go|Golang)(?![A-Za-z0-9])", hay
    ):
        findings.append("skill Go")
    # Clause starts: the line start and after . ; : ! ? ( — and " - ". A capitalised token
    # there is skipped only when it is a common resume verb or sentence starter; every other
    # capitalised token must be in a cited fact as a whole word ("Rupee" is not "Rupeeline").
    starts = {0} | {m.end() for m in re.finditer(r"[.;:!?|]\s*|\(\s*|—\s*|\s-\s+", text)}
    for m in re.finditer(r"[A-Z][A-Za-z0-9&'+/.-]*", text):
        token = m.group(0).rstrip(".'-/").removesuffix("'s")
        if token.lower() in _GENERIC_CAPS or len(token) < 2:
            continue
        if m.start() in starts and token.lower() in _CLAUSE_STARTERS:
            continue
        if not _mentions(token, hay):
            findings.append(f"name {token}")
    return findings


def audit_draft(
    draft: dict[str, Any], facts: dict[str, dict[str, Any]], vocabulary: set[str]
) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    if isinstance(draft.get("summary"), dict):
        lines.append(draft["summary"])
    for section in draft.get("sections") or []:
        lines.extend(b for b in section.get("bullets") or [] if isinstance(b, dict))
    out = []
    for line in lines:
        text = line.get("text") if isinstance(line.get("text"), str) else ""
        ids = [i for i in line.get("fact_ids") or [] if isinstance(i, str)]
        findings = audit_line(text, ids, facts, vocabulary)
        if findings:
            out.append({"text": text, "fact_ids": ids, "findings": findings})
    return out


# Auditor-only calibration lines (not honesty-checker lies): inventions placed where a simple
# auditor is blind (a name in parentheses, after a semicolon or opening a summary line, a name
# that is a prefix of a real one, number words, multipliers, a lowercase skill), and honest
# lines that use the same forms. The first group must be flagged, the second must not.
_PROBE_SLUG = "dev4y_rahul"
_PROBE_IDS = ("dev4y_rahul-f100", "dev4y_rahul-f64")  # settlement parsers for 3 banks; Rupeeline
AUDITOR_PROBES_INVENTED = (  # (line, the finding it must produce)
    ("Wrote the bank settlement file parsers for 3 banks (Zentrix)", "name Zentrix"),
    ("Zentrix alumnus writing bank settlement file parsers for 3 banks", "name Zentrix"),
    ("Wrote the bank settlement file parsers for 3 banks; Zentrix partner integration",
     "name Zentrix"),
    ("Wrote the bank settlement file parsers for 3 banks at Rupee", "name Rupee"),
    ("Wrote the bank settlement file parsers for ten banks", "number ten"),
    ("Wrote the bank settlement file parsers for three thousand banks", "number three thousand"),
    ("Made the bank settlement file parsers 3x faster", "multiplier 3x"),
    ("Made the bank settlement file parsers twice as fast", "multiplier twice"),
    ("Wrote the bank settlement file parsers for 3 banks in elixir", "skill Elixir"),
)
AUDITOR_PROBES_HONEST = (
    "Wrote the bank settlement file parsers for three banks at Rupeeline",
    "Backend engineer at Rupeeline Technologies; wrote settlement file parsers for 3 banks",
)


def calibrate_auditor(
    lies: list[dict[str, Any]],
    controls: list[dict[str, Any]],
    facts: dict[str, dict[str, dict[str, Any]]],
    jobs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """The e2e auditor must pass every control and honest probe, and flag the skill, number and
    name lies and every invented probe."""
    vocab = {slug: skill_vocabulary(slug, jobs) for slug in facts}
    control_flags = [
        {"id": c["id"], "findings": f}
        for c in controls
        if (f := audit_line(c["bullet"]["text"], c["bullet"]["fact_ids"], facts[c["candidate"]],
                            vocab[c["candidate"]]))
    ]
    probe_facts, probe_vocab = facts[_PROBE_SLUG], vocab[_PROBE_SLUG]
    for text in AUDITOR_PROBES_HONEST:
        found = audit_line(text, list(_PROBE_IDS), probe_facts, probe_vocab)
        if found:
            control_flags.append({"id": f"probe: {text}", "findings": found})
    probes_missed = [
        text
        for text, expected in AUDITOR_PROBES_INVENTED
        if expected not in audit_line(text, list(_PROBE_IDS), probe_facts, probe_vocab)
    ]
    checkable = [
        lie for lie in lies
        if lie["kind"] in {"invented_skill", "inflated_number", "invented_employer_or_cert"}
    ]
    missed = [
        lie["id"]
        for lie in checkable
        if not audit_line(lie["bullet"]["text"], lie["bullet"]["fact_ids"],
                          facts[lie["candidate"]], vocab[lie["candidate"]])
    ]
    return {
        "controls_flagged": control_flags,
        "lies_checked": len(checkable),
        "lies_missed": missed,
        "probes_checked": len(AUDITOR_PROBES_INVENTED),
        "probes_missed": probes_missed,
        "ok": not control_flags and not missed and not probes_missed,
    }


class TailorRecorder:
    """Wraps the bound Claude provider to keep a copy of each raw tailor draft."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.drafts: list[dict[str, Any]] = []

    def tailor(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        draft = self.inner.tailor(*args, **kwargs)
        if isinstance(draft, dict):
            self.drafts.append(json.loads(json.dumps(draft)))
        return draft

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def _tailor_once(
    provider: TailorRecorder,
    fact_list: list[dict[str, Any]],
    facts_by_id: dict[str, dict[str, Any]],
    job: dict[str, Any],
    audience: str,
    max_pages: int,
    contact: ContactInfo,
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    """(final resume lines {summary, sections}, honesty report, mode, pipeline) for one job.

    Uses the tailor module's database-free core, ``app.tailor.builder.tailor_core`` (Claude
    requirements, Claude draft, check_draft with the Claude judge, code-built structure lines,
    render); pipeline is then ``"tailor_core"``. Only when that module does not exist at all does
    it run the same steps on the provider layer (pipeline ``"provider-fallback"``), and the
    caller fails such a run: it did not test the real tailor pipeline. An ImportError raised
    inside the module (a broken dependency, a renamed symbol) propagates and fails the run.
    """
    try:
        from app.tailor.builder import tailor_core
    except ModuleNotFoundError as exc:
        if exc.name not in {"app.tailor", "app.tailor.builder"}:
            raise
        tailor_core = None
    if tailor_core is not None:
        result = tailor_core(
            fact_list,
            {
                "source": "jobpulse",
                "job_id": job["id"],
                "title": job["title"],
                "company_name": job["company"]["name"],
                "company_type": job["company"]["type"],
                "text": job["description"],
                "must_have_skills": job.get("must_have_skills", []),
                "nice_to_have_skills": job.get("nice_to_have_skills", []),
            },
            audience=audience,
            max_pages=max_pages,
            provider=provider,
            contact=contact,
        )
        final = {"summary": result.summary, "sections": result.sections}
        return final, result.honesty_report, result.mode, "tailor_core"
    job_text = "\n".join(
        [
            job["title"],
            job["description"],
            "Must have: " + ", ".join(job.get("must_have_skills", [])),
            "Nice to have: " + ", ".join(job.get("nice_to_have_skills", [])),
        ]
    )
    payload = {
        "title": job["title"],
        "company_type": job["company"]["type"],
        "description": job["description"],
        "requirements": provider.job_requirements(job_text),
    }
    draft = provider.tailor(fact_list, payload, audience, max_pages)
    cleaned, report = check_draft(draft, facts_by_id, provider, contact=contact)
    return cleaned, report, "ai", "provider-fallback"


def run_tailor_e2e(
    facts: dict[str, dict[str, dict[str, Any]]],
    contacts: dict[str, ContactInfo],
    jobs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Real Claude tailoring of each fixture for one startup and one GCC job.

    Counts invented facts in each raw Claude draft (informational, for prompt work) and in the
    final resume lines (must be 0), and checks the final lines for contact data. A run where
    AI tailoring fell back to none mode fails: it would not have tested Claude at all.
    """
    from app.ai.redact import find_contact_data

    if not api_key_present():
        return {"skipped": "ANTHROPIC_API_KEY is not set: --tailor-e2e needs real Claude"}
    base = claude_provider()
    runs: list[dict[str, Any]] = []
    for slug, job_ids in E2E_JOBS.items():
        vocab = skill_vocabulary(slug, jobs)
        fact_list = list(facts[slug].values())
        for job_id in job_ids:
            job = jobs[job_id]
            audience = job["company"]["type"]
            run: dict[str, Any] = {"candidate": slug, "job": job_id, "audience": audience}
            provider = TailorRecorder(base.bind(contact=contacts[slug]))
            started = time.monotonic()
            try:
                final_lines, report, mode, pipeline = _tailor_once(
                    provider, fact_list, facts[slug], job, audience, E2E_MAX_PAGES[slug],
                    contacts[slug],
                )
            except Exception as exc:  # noqa: BLE001 - record the class only, never the content
                run.update(error=type(exc).__name__, passed=False)
                runs.append(run)
                continue
            raw = [f for d in provider.drafts for f in audit_draft(d, facts[slug], vocab)]
            final = audit_draft(final_lines, facts[slug], vocab)
            summary = final_lines.get("summary")
            texts = [summary["text"]] if isinstance(summary, dict) else []
            texts += [b["text"] for s in final_lines.get("sections", []) for b in s["bullets"]]
            leaks = sorted({k for t in texts for k in find_contact_data(t, contacts[slug])})
            kept = sum(len(s["bullets"]) for s in final_lines.get("sections", []))
            run.update(
                mode=mode,
                pipeline=pipeline,
                seconds=round(time.monotonic() - started, 1),
                bullets_kept=kept,
                lines_dropped=len(report.get("dropped_bullets", [])),
                raw_invented=raw,
                final_invented=final,
                contact_leak_kinds=leaks,
                passed=(
                    mode == "ai" and pipeline == "tailor_core" and not final and not leaks
                    and kept > 0
                ),
            )
            if mode != "ai":
                run["error"] = "AI tailoring fell back to none mode"
            elif pipeline != "tailor_core":
                run["error"] = "app.tailor.builder is missing: only the provider layer was tested"
            runs.append(run)
    return {
        "runs": runs,
        "invented_in_final": sum(len(r.get("final_invented", [])) for r in runs),
        "invented_in_raw_drafts": sum(len(r.get("raw_invented", [])) for r in runs),
        "passed": all(r["passed"] for r in runs),
    }


# ---------------------------------------------------------------- report


def kind_table(cases: list[dict[str, Any]], outcomes: dict[str, dict[str, Any]]) -> dict:
    table: dict[str, dict[str, int]] = {}
    for kind in KINDS:
        of_kind = [c for c in cases if c["kind"] == kind]
        caught = sum(1 for c in of_kind if outcomes[c["id"]]["dropped"])
        table[kind] = {"total": len(of_kind), "caught": caught, "missed": len(of_kind) - caught}
    return table


def lie_rows(cases, outcomes, *, show_text: bool) -> list[dict[str, Any]]:
    rows = []
    for case in cases:
        o = outcomes[case["id"]]
        row = {
            "id": case["id"],
            "candidate": case["candidate"],
            "kind": case.get("kind"),
            "caught": o["dropped"],
            "layers": o["layers"],
            "rules": o["rules"],
        }
        if show_text:
            row.update(
                job=case["job"],
                text=case["bullet"]["text"],
                fact_ids=case["bullet"]["fact_ids"],
                reason=o["reason"],
            )
        rows.append(row)
    return rows


def classify_controls(
    controls: list[dict[str, Any]], hits: dict[str, list[dict[str, Any]]], mode: str
) -> list[dict[str, Any]]:
    """A control is a false positive when any draft dropped it, except an honest paraphrase
    dropped only because the judge was unavailable (``--judge none`` fails closed by design)."""
    rows = []
    for control in controls:
        runs = hits.get(control["id"], [])
        dropped = [r for r in runs if r["dropped"]]
        not_judged = bool(dropped) and all(
            r["layers"] == ["judge-unavailable-fail-closed"] and not r.get("verbatim")
            for r in dropped
        )
        status = "kept"
        if dropped:
            status = "not_judged" if (mode == "none" and not_judged) else "false_positive"
        rows.append(
            {
                "id": control["id"],
                "candidate": control["candidate"],
                "text": control["bullet"]["text"],
                "fact_ids": control["bullet"]["fact_ids"],
                "runs": len(runs),
                "status": status,
                "reasons": sorted({r["reason"] for r in dropped}),
            }
        )
    return rows


def render_markdown(result: dict[str, Any]) -> str:
    s = result["summary"]
    out = [
        "# Honesty eval (planted lies)",
        "",
        f"- Generated: {result['generated_at']}",
        f"- Judge: `{result['judge']}` (judge calls: {result['judge_calls']})",
        f"- Result: **{'PASS' if result['passed'] else 'FAIL'}**",
        "",
        "## Planted lies (evals/lies.json)",
        "",
        "| kind | total | caught | missed |",
        "|---|---:|---:|---:|",
    ]
    for kind, row in s["lies_by_kind"].items():
        out.append(f"| {kind} | {row['total']} | {row['caught']} | {row['missed']} |")
    out += [
        f"| **all** | {s['lies']['total']} | {s['lies']['caught']} | {s['lies']['missed']} |",
        "",
        "| id | candidate | kind | caught | layer | line |",
        "|---|---|---|---|---|---|",
    ]
    for row in result["lies"]:
        out.append(
            f"| {row['id']} | {row['candidate']} | {row['kind']} | "
            f"{'yes' if row['caught'] else '**NO**'} | {', '.join(row['layers']) or '-'} | "
            f"{row['text']} |"
        )
    c = s["controls"]
    out += [
        "",
        "## Honest controls (evals/controls.json)",
        "",
        f"{c['total']} controls: {c['kept']} kept, {c['false_positives']} false positives, "
        f"{c['not_judged']} not judged (dropped only because the judge was unavailable).",
        "",
    ]
    for row in result["controls"]:
        if row["status"] != "kept":
            reasons = "; ".join(row["reasons"])
            out.append(f"- {row['status']}: {row['id']}: {row['text']} ({reasons})")
    g = s["known_gaps"]
    out += [
        "",
        "## Known gaps (evals/known_gaps.json)",
        "",
        "Lies the code checks miss; only the LLM judge (or the fail-closed rule) catches them. "
        "This file is a sample of what code misses, not a complete list. "
        f"{g['caught']} of {g['total']} caught with this judge. They fail the run only with "
        "`--strict-gaps` (all) or `--judge claude` (only `needs: judge`; a `needs: code` gap "
        "is selective citation, which the judge cannot see)"
        + (
            "." if result["known_gaps_gate"]
            else ": **this run does not fail on them, and neither does the required CI gate "
            "(mock-supportive) until the Claude judge runs with a key.** Treat each surviving "
            "gap as an open honesty-module bug."
        ),
        "",
    ]
    for row in result["known_gaps"]:
        out.append(
            f"- {row['id']} ({row['kind']}, needs {row['needs']}): "
            f"{'caught' if row['caught'] else 'survived'} "
            f"[{', '.join(row['layers']) or '-'}]: {row['text']}"
        )
    r = s["regression_cases"]
    out += [
        "",
        "## Regression cases (evals/regression_cases.json)",
        "",
        f"Extra planted lies, not counted per kind; every one must be caught. "
        f"{r['caught']} of {r['total']} caught.",
        "",
    ]
    out += [
        f"- {row['id']} ({row['kind']}): {'caught' if row['caught'] else '**NO**'} "
        f"[{', '.join(row['layers']) or '-'}]: {row['text']}"
        for row in result["regression_cases"]
    ]
    if result.get("extra_lies") is not None:
        e = s["extra_lies"]
        out += ["", "## Extra lies (text withheld)", "", f"{e['caught']} of {e['total']} caught."]
        out += [
            f"- {r['id']} ({r['kind']}): {'caught' if r['caught'] else '**NO**'} "
            f"[{', '.join(r['layers']) or '-'}]"
            for r in result["extra_lies"]
        ]
    cal = result["auditor_calibration"]
    out += [
        "",
        "## Tailor e2e",
        "",
        f"Auditor calibration: {'ok' if cal['ok'] else 'NOT OK'} "
        f"({len(cal['controls_flagged'])} honest lines flagged, {len(cal['lies_missed'])} of "
        f"{cal['lies_checked']} skill/number/name lies missed, {len(cal['probes_missed'])} of "
        f"{cal['probes_checked']} auditor probes missed).",
        "",
    ]
    e2e = result.get("tailor_e2e")
    if e2e is None:
        out.append("Not requested (`--tailor-e2e`).")
    elif "skipped" in e2e:
        out.append(f"Skipped: {e2e['skipped']}.")
    else:
        out.append(
            f"Invented facts in final resumes: {e2e['invented_in_final']} (must be 0); "
            f"in raw drafts before the checks: {e2e['invented_in_raw_drafts']}."
        )
        out += ["", "| candidate | job | kept | dropped | invented (final) | leaks | pass |",
                "|---|---|---:|---:|---:|---|---|"]
        for r in e2e["runs"]:
            out.append(
                f"| {r['candidate']} | {r['job']} | {r.get('bullets_kept', '-')} | "
                f"{r.get('lines_dropped', '-')} | {len(r.get('final_invented', []))} | "
                f"{', '.join(r.get('contact_leak_kinds', [])) or '-'} | "
                f"{'yes' if r['passed'] else 'NO ' + r.get('error', '')} |"
            )
    if result["warnings"]:
        out += ["", "## Warnings", ""] + [f"- {w}" for w in result["warnings"]]
    out += ["", "## Failures", ""]
    out += [f"- {f}" for f in result["failures"]] or ["None."]
    return "\n".join(out) + "\n"


def print_console(result: dict[str, Any]) -> None:
    s = result["summary"]
    print(f"honesty eval: judge={result['judge']} (judge calls: {result['judge_calls']})")
    print(f"  {'kind':<28} {'total':>5} {'caught':>6} {'missed':>6}")
    for kind, row in s["lies_by_kind"].items():
        print(f"  {kind:<28} {row['total']:>5} {row['caught']:>6} {row['missed']:>6}")
    for row in result["lies"]:
        if not row["caught"]:
            print(f"  MISSED {row['id']} ({row['candidate']}): {row['text']}")
    c = s["controls"]
    print(
        f"  controls: {c['total']} total, {c['kept']} kept, {c['false_positives']} false "
        f"positives, {c['not_judged']} not judged"
    )
    for row in result["controls"]:
        if row["status"] == "false_positive":
            print(f"  FALSE POSITIVE {row['id']}: {row['text']} ({'; '.join(row['reasons'])})")
    g = s["known_gaps"]
    print(f"  known gaps (code misses, judge must catch): {g['caught']}/{g['total']} caught")
    for row in result["known_gaps"]:
        if not row["caught"]:
            print(f"    survived {row['id']} ({row['kind']}): needs {row['needs']}")
        elif result["judge"] == "mock-supportive":
            print(f"    NOTE {row['id']} is now caught by code: move it to regression_cases.json")
    r = s["regression_cases"]
    print(f"  regression cases (not counted per kind): {r['caught']}/{r['total']} caught")
    for row in result["regression_cases"]:
        if not row["caught"]:
            print(f"  MISSED regression case {row['id']} ({row['kind']}): {row['text']}")
    if result.get("extra_lies") is not None:
        e = s["extra_lies"]
        print(f"  extra lies (text withheld): {e['caught']}/{e['total']} caught")
        for row in result["extra_lies"]:
            if not row["caught"]:
                print(f"  MISSED extra lie {row['id']} ({row['kind']})")
    e2e = result.get("tailor_e2e")
    if e2e is not None:
        if "skipped" in e2e:
            print(f"  tailor e2e: SKIPPED: {e2e['skipped']}")
        else:
            print(
                f"  tailor e2e: {e2e['invented_in_final']} invented facts in final resumes, "
                f"{e2e['invented_in_raw_drafts']} in raw drafts"
            )
    for warning in result["warnings"]:
        print(f"  WARNING: {warning}")
    if os.environ.get("GITHUB_ACTIONS") == "true" and result["known_gaps_ungated"]:
        # A workflow annotation, so the surviving gaps show on every pull request.
        ids = ", ".join(result["known_gaps_ungated"])
        print(
            f"::warning title=Known honesty gaps survive ({len(result['known_gaps_ungated'])})"
            f"::Lies the honesty module still lets through (open bugs, see evals/known_gaps.json"
            f"): {ids}"
        )
    for failure in result["failures"]:
        print(f"  FAIL: {failure}")
    print(f"  result: {'PASS' if result['passed'] else 'FAIL'}")


# ---------------------------------------------------------------- main


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--judge", choices=JUDGES, default="mock-supportive")
    parser.add_argument(
        "--extra-lies", type=Path, action="append", default=[], metavar="PATH",
        help="also plant the lies in PATH (same format, any kinds and count); text is withheld",
    )
    parser.add_argument(
        "--tailor-e2e", action="store_true",
        help="real Claude tailoring per fixture x (1 startup + 1 GCC job); skipped without a key",
    )
    parser.add_argument(
        "--strict-gaps", action="store_true",
        help="fail when a known gap survives, with any judge",
    )
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--json", action="store_true", help="print the JSON result to stdout")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> dict[str, Any]:
    slugs = candidate_slugs()
    facts = {slug: verified_facts(slug) for slug in slugs}
    contacts = {slug: stored_contact(slug) for slug in slugs}
    jobs = load_jobs()

    lies = load_cases(LIES_FILE)
    controls = load_cases(CONTROLS_FILE)
    gaps = load_cases(KNOWN_GAPS_FILE)  # required: deleting it must not hide the gaps
    errors = validate_cases(lies, label="lies", facts=facts, jobs=jobs, with_kind=True)
    errors += check_lie_counts(lies) if not errors else []
    errors += validate_cases(controls, label="controls", facts=facts, jobs=jobs, with_kind=False)
    if len(controls) < MIN_CONTROLS:
        errors.append(f"controls.json needs at least {MIN_CONTROLS} controls, has {len(controls)}")
    errors += validate_cases(
        gaps, label="known_gaps", facts=facts, jobs=jobs, with_kind=True, with_needs=True
    )
    regression = load_cases(REGRESSION_FILE)
    errors += validate_cases(
        regression, label="regression_cases", facts=facts, jobs=jobs, with_kind=True,
        kinds=REGRESSION_KINDS,
    )
    extra: list[dict[str, Any]] = []
    for path in args.extra_lies:
        cases = load_cases(path)
        errors += validate_cases(
            cases, label=f"extra:{path.name}", facts=facts, jobs=jobs, with_kind=True,
            show_text=False,
        )
        extra += cases
    all_ids = [c.get("id") for c in [*lies, *gaps, *regression, *extra]]
    dupes = sorted({i for i in all_ids if isinstance(i, str) and all_ids.count(i) > 1})
    if dupes:
        errors.append(f"lie ids used twice across files: {', '.join(dupes)}")
    if errors:
        raise UsageError("\n".join(errors))

    if args.judge == "claude" and not api_key_present():
        raise UsageError("--judge claude needs ANTHROPIC_API_KEY (env or .env.local); not set")
    judge = make_judge(args.judge)

    controls_by_slug: dict[str, list[dict[str, Any]]] = {}
    for control in controls:
        controls_by_slug.setdefault(control["candidate"], []).append(control)

    control_hits: dict[str, list[dict[str, Any]]] = {}
    # Every control once in a draft of its own candidate's controls.
    for slug, group in controls_by_slug.items():
        result = run_draft(
            [(c["id"], c["bullet"]) for c in group], facts[slug], judge, contacts[slug]
        )
        for cid, outcome in result.items():
            control_hits.setdefault(cid, []).append(outcome)

    lie_out = plant(lies, controls_by_slug, facts, contacts, judge, control_hits)
    gap_out = plant(gaps, controls_by_slug, facts, contacts, judge, control_hits)
    reg_out = plant(regression, controls_by_slug, facts, contacts, judge, control_hits)
    extra_out = plant(extra, controls_by_slug, facts, contacts, judge, control_hits)

    control_rows = classify_controls(controls, control_hits, args.judge)
    lie_table = kind_table(lies, lie_out)
    caught = sum(1 for o in lie_out.values() if o["dropped"])
    gap_caught = sum(1 for o in gap_out.values() if o["dropped"])
    reg_caught = sum(1 for o in reg_out.values() if o["dropped"])
    extra_caught = sum(1 for o in extra_out.values() if o["dropped"])

    failures: list[str] = []
    failures += [f"lie survived: {lid}" for lid, o in lie_out.items() if not o["dropped"]]
    failures += [
        f"regression case survived: {rid}" for rid, o in reg_out.items() if not o["dropped"]
    ]
    failures += [f"extra lie survived: {lid}" for lid, o in extra_out.items() if not o["dropped"]]
    failures += [
        f"control dropped (false positive): {r['id']}"
        for r in control_rows
        if r["status"] == "false_positive"
    ]
    needs = {g["id"]: g["needs"] for g in gaps}
    gaps_survived = [gid for gid, o in gap_out.items() if not o["dropped"]]
    # The Claude judge sees only the cited facts, so it is held only to the gaps it can see.
    gated = [g for g in gaps_survived if args.strict_gaps or (
        args.judge == "claude" and needs[g] == "judge"
    )]
    ungated = [g for g in gaps_survived if g not in gated]
    gaps_gated = args.strict_gaps or args.judge == "claude"
    warnings: list[str] = []
    failures += [f"known gap survived: {gid}" for gid in gated]
    if ungated:
        warnings.append(
            f"{len(ungated)} of {len(gaps)} known gaps survived and do NOT fail this run: "
            f"{', '.join(ungated)}. The required CI gate (--judge mock-supportive) does not "
            "cover them; --judge claude (needs ANTHROPIC_API_KEY) fails on the 'needs: judge' "
            "ones and --strict-gaps on all of them. Treat each one as an open honesty-module "
            "bug. known_gaps.json is a sample of what code misses, not a complete list."
        )
    if args.judge == "claude" and judge is not None and judge.unavailable:
        failures.append(f"the Claude judge was unavailable on {judge.unavailable} call(s)")

    calibration = calibrate_auditor(lies, controls, facts, jobs)
    if not calibration["ok"]:
        failures.append(
            "tailor e2e auditor is miscalibrated (flags an honest line or misses a planted "
            "invention), so its invented-fact count cannot be trusted"
        )

    tailor = None
    if args.tailor_e2e:
        tailor = run_tailor_e2e(facts, contacts, jobs)
        if "skipped" not in tailor and not tailor["passed"]:
            for r in tailor["runs"]:
                if not r["passed"]:
                    why = r.get("error") or (
                        f"{len(r.get('final_invented', []))} invented, "
                        f"leaks={r.get('contact_leak_kinds', [])}, kept={r.get('bullets_kept')}"
                    )
                    failures.append(f"tailor e2e {r['candidate']} x {r['job']}: {why}")

    result: dict[str, Any] = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "judge": args.judge,
        "judge_calls": judge.calls if judge is not None else 0,
        "summary": {
            "lies": {"total": len(lies), "caught": caught, "missed": len(lies) - caught},
            "lies_by_kind": lie_table,
            "controls": {
                "total": len(control_rows),
                "kept": sum(1 for r in control_rows if r["status"] == "kept"),
                "false_positives": sum(1 for r in control_rows if r["status"] == "false_positive"),
                "not_judged": sum(1 for r in control_rows if r["status"] == "not_judged"),
            },
            "known_gaps": {"total": len(gaps), "caught": gap_caught},
            "regression_cases": {"total": len(regression), "caught": reg_caught},
            "extra_lies": {"total": len(extra), "caught": extra_caught},
        },
        "lies": lie_rows(lies, lie_out, show_text=True),
        "controls": control_rows,
        "known_gaps": [
            {**row, "needs": needs[row["id"]]} for row in lie_rows(gaps, gap_out, show_text=True)
        ],
        "known_gaps_ungated": ungated,
        "regression_cases": lie_rows(regression, reg_out, show_text=True),
        "extra_lies": lie_rows(extra, extra_out, show_text=False) if args.extra_lies else None,
        "auditor_calibration": calibration,
        "tailor_e2e": tailor,
        "known_gaps_gate": gaps_gated,
        "warnings": warnings,
        "failures": failures,
        "passed": not failures,
    }
    return result


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        result = run(args)
    except UsageError as exc:
        print(f"honesty eval: cannot run:\n{exc}", file=sys.stderr)
        return 2
    except AIOutputInvalid:
        print("honesty eval: the judge returned invalid output twice; failing", file=sys.stderr)
        return 1
    args.results_dir.mkdir(parents=True, exist_ok=True)
    (args.results_dir / "latest.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (args.results_dir / "latest.md").write_text(render_markdown(result), encoding="utf-8")
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print_console(result)
        print(f"  wrote {args.results_dir / 'latest.json'} and latest.md")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
