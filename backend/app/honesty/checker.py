"""check_draft: run every honesty layer on a tailor draft and build the honesty report.

Order (contracts/README.md): citation check, code checks and the inflation pre-judge, then the
LLM judge on the lines still standing. Every failing line is dropped; nothing is rewritten.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.ai.redact import redact_contacts
from app.domain import AIUnavailable, ContactInfo
from app.honesty.rules import (
    cited_ids,
    is_usable_fact,
    run_code_checks,
    run_inflation_checks,
    verified_skills_of,
)

logger = logging.getLogger("proofcv.honesty")

SUMMARY_INDEX = -1
JUDGE_ISSUES = frozenset(
    {"none", "stronger_verb", "bigger_scope", "vaguer_number", "unsupported_meaning", "other"}
)
JUDGE_FACT_FIELDS = (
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
JUDGE_SKIPPED_NOTE = (
    "judge skipped: no AI provider available; only lines that repeat a cited fact's own text "
    "were kept"
)
JUDGE_UNAVAILABLE_REASON = "judge unavailable: paraphrase not judged"


def _normalise(text: str) -> str:
    """Case, whitespace and trailing punctuation folded, for the verbatim comparison."""
    return " ".join(text.casefold().split()).strip(" .;")


def is_verbatim(line: dict[str, Any], facts_by_id: dict[str, dict[str, Any]]) -> bool:
    """The line's text is exactly the text of one of its cited facts (the AI_PROVIDER=none path)."""
    text = _normalise(_text(line))
    if not text:
        return False
    for fid in cited_ids(line):
        fact_text = (facts_by_id.get(fid) or {}).get("text")
        if isinstance(fact_text, str) and _normalise(fact_text) == text:
            return True
    return False


@dataclass
class HonestyResult:
    draft: dict[str, Any]
    report: dict[str, Any]
    inflation: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    judge_ran: bool = False


def _flatten(draft: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """(bullet_index, line) for the summary (-1) and every section bullet in draft order."""
    lines: list[tuple[int, dict[str, Any]]] = []
    summary = draft.get("summary")
    if isinstance(summary, dict):
        lines.append((SUMMARY_INDEX, summary))
    index = 0
    for section in draft.get("sections") or []:
        bullets = section.get("bullets") if isinstance(section, dict) else None
        for bullet in bullets or []:
            lines.append((index, bullet if isinstance(bullet, dict) else {}))
            index += 1
    return lines


def _text(line: dict[str, Any]) -> str:
    text = line.get("text")
    return text if isinstance(text, str) else ""


def _judge_fact(fact: dict[str, Any]) -> dict[str, Any]:
    return {key: copy.deepcopy(fact.get(key)) for key in JUDGE_FACT_FIELDS}


def _valid_verdict(v: Any) -> dict[str, Any] | None:
    if not isinstance(v, dict):
        return None
    index, supported = v.get("bullet_index"), v.get("supported")
    if not isinstance(index, int) or isinstance(index, bool) or not isinstance(supported, bool):
        return None
    issue = v.get("issue") if v.get("issue") in JUDGE_ISSUES else "other"
    explanation = v.get("explanation") if isinstance(v.get("explanation"), str) else ""
    return {
        "bullet_index": index,
        "supported": supported,
        "issue": issue,
        "explanation": explanation,
    }


def run_honesty(
    draft: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    provider: Any,
    *,
    contact: ContactInfo | None = None,
    allowed_names: set[str] | None = None,
    now: datetime | None = None,
) -> HonestyResult:
    """Like :func:`check_draft`, also returning the inflation findings and run notes."""
    draft = draft if isinstance(draft, dict) else {}
    now = now or datetime.now(UTC)
    lines = _flatten(draft)
    verified_skills = verified_skills_of(facts_by_id)
    names = set(allowed_names or ())

    items = [{**line, "bullet_index": index} for index, line in lines]
    code_checks = run_code_checks(items, facts_by_id, verified_skills, names)
    inflation = run_inflation_checks(items, facts_by_id, today=now.strftime("%Y-%m"))

    reasons: dict[int, list[str]] = {}
    for check in code_checks:
        reasons.setdefault(check["bullet_index"], []).append(f"{check['rule']}: {check['detail']}")
    for finding in inflation:
        reasons.setdefault(finding["bullet_index"], []).append(
            f"{finding['issue']} (code pre-check): {finding['detail']}"
        )
    for index, line in lines:
        if not _text(line).strip() and index not in reasons:
            reasons[index] = ["empty line"]

    # Layer 4: the judge sees only the lines that cleared every code check.
    notes: list[str] = []
    verdicts: list[dict[str, Any]] = []
    judge_ran = False
    to_judge = [
        {
            "bullet_index": index,
            "text": _text(line),
            "facts": [_judge_fact(facts_by_id[i]) for i in cited_ids(line)],
        }
        for index, line in lines
        if index not in reasons
    ]
    if to_judge:
        try:
            if provider is None:
                raise AIUnavailable("no provider")
            if contact is not None:
                result = provider.judge(to_judge, contact=contact)
            else:
                result = provider.judge(to_judge)
            judge_ran = True
        except AIUnavailable:
            # Fail closed: without the judge, only a cited fact's own words may stand.
            notes.append(JUDGE_SKIPPED_NOTE)
            logger.info("honesty judge skipped: AI unavailable")
            result = None
            for index, line in lines:
                if index not in reasons and not is_verbatim(line, facts_by_id):
                    reasons[index] = [JUDGE_UNAVAILABLE_REASON]
        if judge_ran:
            sent = {item["bullet_index"] for item in to_judge}
            raw = result.get("verdicts") if isinstance(result, dict) else None
            by_index: dict[int, list[dict[str, Any]]] = {}
            for v in raw if isinstance(raw, list) else []:
                verdict = _valid_verdict(v)
                if verdict is None or verdict["bullet_index"] not in sent:
                    continue
                verdicts.append(verdict)
                by_index.setdefault(verdict["bullet_index"], []).append(verdict)
            for index in sorted(sent):
                given = by_index.get(index)
                if not given:
                    # Fail closed: a line the judge did not clear is not on the resume.
                    reasons.setdefault(index, []).append("judge returned no verdict")
                    continue
                for verdict in given:
                    if not verdict["supported"] or verdict["issue"] != "none":
                        reasons.setdefault(index, []).append(
                            f"judge {verdict['issue']}: {verdict['explanation']}".rstrip(": ")
                        )

    # Build the cleaned draft: drop every failed line, never rewrite one.
    cleaned = copy.deepcopy(draft)
    dropped: list[dict[str, Any]] = []
    for index, line in lines:
        if index in reasons:
            dropped.append(
                {
                    "bullet_index": index,
                    # Contact data a line should never have held is not kept in the report.
                    "text": redact_contacts(_text(line), contact),
                    "fact_ids": cited_ids(line),
                    "reason": "; ".join(reasons[index]),
                }
            )
    summary = cleaned.get("summary")
    if not isinstance(summary, dict) or SUMMARY_INDEX in reasons:
        cleaned["summary"] = None
    sections_out: list[dict[str, Any]] = []
    index = 0
    kept_bullets = 0
    for section in cleaned.get("sections") or []:
        if not isinstance(section, dict):
            continue
        kept: list[dict[str, Any]] = []
        for bullet in section.get("bullets") or []:
            if index not in reasons and isinstance(bullet, dict):
                kept.append({"text": _text(bullet), "fact_ids": cited_ids(bullet)})
            index += 1
        if kept:
            sections_out.append({**section, "bullets": kept})
            kept_bullets += len(kept)
    cleaned["sections"] = sections_out
    cleaned["selected_fact_ids"] = [
        fid
        for fid in cleaned.get("selected_fact_ids") or []
        if isinstance(fid, str) and is_usable_fact(facts_by_id.get(fid))
    ]
    cleaned.setdefault("keyword_coverage", {"covered": [], "missing": []})
    cleaned.setdefault("gaps", [])

    report = {
        "passed": kept_bullets > 0,
        "dropped_bullets": dropped,
        "code_checks": code_checks,
        "judge": verdicts,
        "checked_at": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    logger.info(
        "honesty checks: %d lines, %d dropped, judge=%s",
        len(lines),
        len(dropped),
        "ran" if judge_ran else "skipped",
    )
    return HonestyResult(cleaned, report, inflation, notes, judge_ran)


def check_draft(
    draft: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    provider: Any,
    *,
    contact: ContactInfo | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the honesty layers on a tailor_output draft.

    Returns ``(cleaned_draft, honesty_report)``. Lines without fact ids or citing a fact that
    is unknown, unverified, rejected or private are dropped first; then the code rules and the
    inflation pre-judge run; then ``provider.judge`` on the lines still standing.

    When the judge is unavailable (``provider`` is None or ``judge`` raises
    :class:`AIUnavailable`), it fails closed: only lines whose text is exactly a cited fact's
    own text (case and whitespace folded) are kept, which is what AI_PROVIDER=none produces.
    Every other line is dropped with the reason ``"judge unavailable: paraphrase not judged"``,
    so the stored report shows that layer 4 did not run.

    :class:`AIOutputInvalid` (malformed verdicts, twice) and any other provider error are NOT
    caught: they propagate to the caller, which must fail the request rather than treat the
    draft as checked. A verdict list that simply omits a line drops that line.

    Every flagged line is dropped. A failed summary becomes ``null`` (never rewritten) and the
    report still passes if bullets remain; ``passed`` is False when no bullet is left.
    """
    result = run_honesty(draft, facts_by_id, provider, contact=contact)
    return result.draft, result.report
