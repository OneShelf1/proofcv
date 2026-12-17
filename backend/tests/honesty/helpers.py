"""Shared helpers for the honesty tests: fixture facts and fake AI providers (no network)."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.domain import AIUnavailable

REPO_ROOT = Path(__file__).resolve().parents[3]
CANDIDATES = REPO_ROOT / "fixtures" / "candidates"
SLUGS = ("dev4y_rahul", "fresher_ananya", "gcc_manager_meera")
SCHEMAS = REPO_ROOT / "contracts" / "schemas"


@lru_cache
def ground_truth(slug: str) -> dict[str, Any]:
    return json.loads((CANDIDATES / slug / "expected" / "ground_truth.json").read_text("utf-8"))


def verified_facts(slug: str) -> dict[str, dict[str, Any]]:
    """Every ground-truth fact (links aside: they are contact data) as a verified fact."""
    facts: dict[str, dict[str, Any]] = {}
    for fact in ground_truth(slug)["facts"]:
        if fact["type"] == "link":
            continue
        facts[fact["id"]] = {
            **fact,
            "status": "verified",
            "visibility": "resume",
            "evidence": None,
        }
    return facts


def fid(slug: str, short: str) -> str:
    return f"{slug}-{short}"


def ids(slug: str, *shorts: str) -> list[str]:
    return [fid(slug, s) for s in shorts]


class SupportiveJudge:
    """A judge that says every line is supported, so only the code rules can catch a lie."""

    name = "fake"

    def __init__(self) -> None:
        self.calls: list[list[dict[str, Any]]] = []

    def judge(self, items: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
        self.calls.append(items)
        return {
            "verdicts": [
                {
                    "bullet_index": item["bullet_index"],
                    "supported": True,
                    "issue": "none",
                    "explanation": "Matches the cited facts.",
                }
                for item in items
            ]
        }


class FlaggingJudge(SupportiveJudge):
    """Flags the lines whose bullet_index is in ``flag``; may also skip some verdicts."""

    def __init__(self, flag: set[int], omit: set[int] | None = None) -> None:
        super().__init__()
        self.flag = flag
        self.omit = omit or set()

    def judge(self, items: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
        self.calls.append(items)
        verdicts = []
        for item in items:
            i = item["bullet_index"]
            if i in self.omit:
                continue
            bad = i in self.flag
            verdicts.append(
                {
                    "bullet_index": i,
                    "supported": not bad,
                    "issue": "stronger_verb" if bad else "none",
                    "explanation": "Says led; the fact says helped." if bad else "Supported.",
                }
            )
        return {"verdicts": verdicts}


class UnavailableJudge:
    name = "none"

    def __init__(self) -> None:
        self.calls = 0

    def judge(self, items: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
        self.calls += 1
        raise AIUnavailable("AI_PROVIDER=none")


def draft(
    bullets: list[dict[str, Any]],
    summary: dict[str, Any] | None = None,
    selected: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "summary": summary,
        "sections": [{"name": "Experience", "bullets": bullets}],
        "selected_fact_ids": selected
        if selected is not None
        else sorted({i for b in bullets for i in b.get("fact_ids", [])}),
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
    }


_CHECKED_AT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$")
_RULES = {
    "missing_fact_ids",
    "unverified_fact",
    "number_not_in_facts",
    "skill_not_verified",
    "name_not_in_facts",
}
_ISSUES = {"none", "stronger_verb", "bigger_scope", "vaguer_number", "unsupported_meaning", "other"}


def assert_report_shape(report: dict[str, Any]) -> None:
    """The honesty_report contract, checked by hand (jsonschema is not a backend dependency)."""
    assert set(report) == {"passed", "dropped_bullets", "code_checks", "judge", "checked_at"}
    assert isinstance(report["passed"], bool)
    assert _CHECKED_AT.match(report["checked_at"])
    for d in report["dropped_bullets"]:
        assert set(d) == {"bullet_index", "text", "fact_ids", "reason"}
        assert isinstance(d["bullet_index"], int) and d["bullet_index"] >= -1
        assert isinstance(d["text"], str) and isinstance(d["reason"], str)
        assert all(isinstance(i, str) for i in d["fact_ids"])
    for c in report["code_checks"]:
        assert set(c) == {"bullet_index", "rule", "detail"}
        assert c["rule"] in _RULES
        assert isinstance(c["bullet_index"], int) and c["bullet_index"] >= -1
    for v in report["judge"]:
        assert set(v) == {"bullet_index", "supported", "issue", "explanation"}
        assert v["issue"] in _ISSUES and isinstance(v["supported"], bool)


def assert_tailor_shape(out: dict[str, Any]) -> None:
    assert set(out) == {"summary", "sections", "selected_fact_ids", "keyword_coverage", "gaps"}
    if out["summary"] is not None:
        assert set(out["summary"]) == {"text", "fact_ids"} and out["summary"]["fact_ids"]
    for section in out["sections"]:
        assert set(section) == {"name", "bullets"}
        for bullet in section["bullets"]:
            assert set(bullet) == {"text", "fact_ids"} and bullet["fact_ids"]
