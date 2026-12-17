"""Test data for tailoring: the fictional fixture candidates, the JobPulse stub's jobs and a
scriptable fake AI provider. Never real people, never a real AI call."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from typing import Any

from app.domain import AIUnavailable, ContactInfo
from app.honesty.skills import _ALIAS_TO_KEY
from app.tailor.builder import TailorResult
from app.tailor.service import resolve_job
from tests.render.helpers import REPO_ROOT, SPECS, contact_info, load_ground_truth

JOBS_FILE = REPO_ROOT / "jobpulse-stub" / "data" / "jobs.json"
SLUGS = ("fresher_ananya", "dev4y_rahul", "gcc_manager_meera")

# (startup job, GCC job) from jobpulse-stub/data/jobs.json for each fixture candidate.
JOB_PAIRS: dict[str, tuple[str, str]] = {
    "fresher_ananya": ("jp_nimbuspatra-sde1-fullstack", "jp_altmark-graduate-engineer-trainee"),
    "dev4y_rahul": ("jp_rupeeloom-backend-java", "jp_nordhavn-senior-backend"),
    "gcc_manager_meera": ("jp_rupeeloom-backend-java", "jp_veridian-engineering-manager"),
}

FACT_KEYS = (
    "id",
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
)


def stub_jobs() -> dict[str, dict[str, Any]]:
    return {job["id"]: job for job in json.loads(JOBS_FILE.read_text("utf-8"))}


class FakeJobs:
    """Stands in for JobPulseClient (open jobs only)."""

    def __init__(self) -> None:
        self.jobs = stub_jobs()

    def get_job(self, job_id: str, *, require_open: bool = True) -> dict[str, Any]:
        return copy.deepcopy(self.jobs[job_id])


def job_input(job_id: str) -> dict[str, Any]:
    """The tailor job dict for a stub job, through the real conversion."""
    return resolve_job(job_id=job_id, job_description=None, jobs_client=FakeJobs())


def pasted_job(text: str) -> dict[str, Any]:
    return resolve_job(job_id=None, job_description=text)


def curated_ids(slug: str) -> set[str]:
    """The de-duplicated fact set the render tests use: what a candidate would verify."""
    ids: set[str] = set()
    for _name, lines in SPECS[slug]:
        for line in lines:
            if len(line) == 2 and isinstance(line[1], list):
                ids.update(line[1])
            else:
                ids.update(line)
    return {f"{slug}-{short}" for short in ids}


def fixture_facts(slug: str, *, all_verified: bool = False) -> list[dict[str, Any]]:
    """Every ground-truth fact: the curated ones verified, the rest left unverified."""
    chosen = curated_ids(slug)
    facts = []
    for raw in load_ground_truth(slug)["facts"]:
        fact = {key: copy.deepcopy(raw.get(key)) for key in FACT_KEYS}
        fact["metrics"] = fact["metrics"] or []
        fact["skills"] = fact["skills"] or []
        verified = all_verified or raw["id"] in chosen
        fact["status"] = "verified" if verified else "unverified"
        fact["visibility"] = "resume"
        facts.append(fact)
    return facts


def contact(slug: str) -> ContactInfo:
    return contact_info(slug)


def fid(slug: str, short: str) -> str:
    return f"{slug}-{short}"


# --------------------------------------------------------------------------- assertions


def usable(facts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f["id"]: f for f in facts if f["status"] == "verified" and f["visibility"] == "resume"}


def verified_skill_names(facts_by_id: dict[str, dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for fact in facts_by_id.values():
        names.update(s for s in fact.get("skills") or [])
        if fact["type"] == "skill":
            names.add(fact["text"])
    return names


def _alias_key(name: str) -> str | None:
    return _ALIAS_TO_KEY.get(re.sub(r"\s+", " ", name.strip()).lower())


def allowed_texts(fact: dict[str, Any]) -> set[str]:
    """A fact's own text, and the same text without a leading '<title>:' prefix."""
    text = fact["text"]
    out = {text.casefold()}
    title = (fact.get("title") or "").strip()
    if title and text.casefold().startswith(title.casefold()):
        rest = text[len(title) :]
        for sep in (":", " -", " –", " —", " |"):
            if rest.startswith(sep):
                out.add(rest[len(sep) :].strip().casefold())
    return out


def split_skills(line: str) -> list[str]:
    """Split a skills line on ", " outside parentheses ("AWS (EC2, S3, Lambda)" is one item)."""
    items, depth, current = [], 0, ""
    for index, char in enumerate(line):
        depth += char == "("
        depth -= char == ")"
        if char == "," and depth == 0 and line[index + 1 : index + 2] == " ":
            items.append(current)
            current = ""
            continue
        current += char
    items.append(current)
    return [item.strip() for item in items if item.strip()]


def assert_no_invention(result: TailorResult, facts: list[dict[str, Any]], *, verbatim: bool):
    """Every line cites verified, resume-visible facts; with ``verbatim`` every bullet is one
    cited fact's own text and every skills item is a verified skill (or the job's spelling of
    the very same skill)."""
    by_id = usable(facts)
    skill_names = verified_skill_names(by_id)
    alias_keys = {_alias_key(n) for n in skill_names} - {None}
    if verbatim:
        assert result.summary is None
    for section in result.sections:
        for bullet in section["bullets"]:
            assert bullet["fact_ids"], bullet
            for fact_id in bullet["fact_ids"]:
                assert fact_id in by_id, f"cites a fact that is not verified: {fact_id}"
            if section["name"] == "Skills":
                for item in split_skills(bullet["text"]):
                    assert item in skill_names or _alias_key(item) in alias_keys, item
                continue
            if verbatim:
                allowed = set().union(*(allowed_texts(by_id[i]) for i in bullet["fact_ids"]))
                assert bullet["text"].casefold() in allowed, bullet["text"]


def assert_gaps_not_on_resume(result: TailorResult) -> None:
    texts = [b["text"] for s in result.sections for b in s["bullets"]]
    if result.summary:
        texts.append(result.summary["text"])
    for gap in result.gaps:
        pattern = r"(?<![A-Za-z0-9])" + re.escape(gap["skill"]) + r"(?![A-Za-z0-9])"
        for text in texts:
            assert not re.search(pattern, text, re.I), (gap["skill"], text)


# --------------------------------------------------------------------------- fake AI provider


Verdict = Callable[[dict[str, Any]], dict[str, Any]]


def supported(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "bullet_index": item["bullet_index"],
        "supported": True,
        "issue": "none",
        "explanation": "Matches the cited facts.",
    }


class FakeProvider:
    """A scriptable AI provider: returns a fixed tailor draft and judges by rule.

    ``judge_lies`` maps a line's text to the judge issue it gets; everything else is
    supported. Records every call so tests can check what would have been sent.
    """

    name = "fake"

    def __init__(
        self,
        draft: dict[str, Any] | None = None,
        *,
        requirements: dict[str, Any] | None = None,
        judge_lies: dict[str, str] | None = None,
        tailor_error: Exception | None = None,
        judge_error: Exception | None = None,
    ) -> None:
        self.draft = draft
        self.requirements = requirements
        self.judge_lies = judge_lies or {}
        self.tailor_error = tailor_error
        self.judge_error = judge_error
        self.calls: list[tuple[str, Any]] = []
        self.bound: dict[str, Any] | None = None

    def bind(self, **context: Any) -> FakeProvider:
        self.bound = context
        return self

    def job_requirements(self, job_text: str, **_kw: Any) -> dict[str, Any]:
        self.calls.append(("job_requirements", job_text))
        if self.requirements is None:
            raise AIUnavailable("fake: no requirements")
        return copy.deepcopy(self.requirements)

    def tailor(self, facts, job, audience, max_pages, **_kw: Any) -> dict[str, Any]:
        self.calls.append(("tailor", copy.deepcopy((facts, job, audience, max_pages))))
        if self.tailor_error is not None:
            raise self.tailor_error
        return copy.deepcopy(self.draft)

    def judge(self, items, **_kw: Any) -> dict[str, Any]:
        self.calls.append(("judge", copy.deepcopy(items)))
        if self.judge_error is not None:
            raise self.judge_error
        verdicts = []
        for item in items:
            issue = self.judge_lies.get(item["text"])
            if issue is None:
                verdicts.append(supported(item))
            else:
                verdicts.append(
                    {
                        "bullet_index": item["bullet_index"],
                        "supported": False,
                        "issue": issue,
                        "explanation": f"fake judge: {issue}",
                    }
                )
        return {"verdicts": verdicts}

    def called(self, name: str) -> list[Any]:
        return [args for call, args in self.calls if call == name]
