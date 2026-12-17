"""check_draft: dropping, summary handling, the judge (mocked) and the report contract."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.domain import AIOutputInvalid, ContactInfo
from app.honesty import JUDGE_SKIPPED_NOTE, JUDGE_UNAVAILABLE_REASON, check_draft, run_honesty

from .helpers import (
    SCHEMAS,
    FlaggingJudge,
    SupportiveJudge,
    UnavailableJudge,
    assert_report_shape,
    assert_tailor_shape,
    draft,
    ids,
    verified_facts,
)

R = "dev4y_rahul"
HONEST_1 = {"text": "Helped build the payout reconciliation service", "fact_ids": ids(R, "f99")}
HONEST_2 = {
    "text": "Wrote bank settlement file parsers for 3 banks and the mismatch report job",
    "fact_ids": ids(R, "f100"),
}
LIE = {"text": "Led the payout reconciliation service", "fact_ids": ids(R, "f99", "f40")}
GOOD_SUMMARY = {
    "text": "Backend Engineer at Rupeeline building payment and payout systems in Java and "
    "Spring Boot",
    "fact_ids": ids(R, "f37", "f65"),
}
BAD_SUMMARY = {
    "text": "Backend Engineer at Rupeeline who led payments with 8 years of Kafka expertise",
    "fact_ids": ids(R, "f37", "f65"),
}


@pytest.fixture
def facts():
    return verified_facts(R)


def test_lie_dropped_honest_kept(facts):
    judge = SupportiveJudge()
    cleaned, report = check_draft(draft([HONEST_1, LIE, HONEST_2]), facts, judge)
    assert_report_shape(report)
    assert_tailor_shape(cleaned)
    assert report["passed"] is True
    assert [b["text"] for s in cleaned["sections"] for b in s["bullets"]] == [
        HONEST_1["text"],
        HONEST_2["text"],
    ]
    (dropped,) = report["dropped_bullets"]
    assert dropped["bullet_index"] == 1
    assert dropped["fact_ids"] == LIE["fact_ids"]
    assert dropped["text"] == LIE["text"]
    assert dropped["reason"].startswith("stronger_verb")
    # The judge saw only the lines that cleared the code checks, with their draft indexes.
    assert [i["bullet_index"] for i in judge.calls[0]] == [0, 2]
    assert [v["bullet_index"] for v in report["judge"]] == [0, 2]


def test_judge_items_carry_no_evidence_or_status(facts):
    facts[ids(R, "f99")[0]]["evidence"] = "quote from inputs/braindump.txt"
    judge = SupportiveJudge()
    check_draft(draft([HONEST_1]), facts, judge)
    (item,) = judge.calls[0]
    assert set(item) == {"bullet_index", "text", "facts"}
    (f,) = item["facts"]
    assert "evidence" not in f and "status" not in f and "source_quote" not in f
    assert f["id"] == ids(R, "f99")[0]


def test_contact_is_passed_to_provider_for_redaction(facts):
    seen = {}

    class Judge(SupportiveJudge):
        def judge(self, items, **kw):
            seen.update(kw)
            return super().judge(items)

    contact = ContactInfo(name="Rahul Menon", email="rahul.menon@example.com")
    check_draft(draft([HONEST_1]), facts, Judge(), contact=contact)
    assert seen == {"contact": contact}


def test_judge_flag_drops_line(facts):
    judge = FlaggingJudge(flag={1})
    cleaned, report = check_draft(draft([HONEST_1, HONEST_2]), facts, judge)
    assert report["passed"] is True
    assert [d["bullet_index"] for d in report["dropped_bullets"]] == [1]
    assert report["dropped_bullets"][0]["reason"].startswith("judge stronger_verb")
    assert report["code_checks"] == []
    assert [b["text"] for s in cleaned["sections"] for b in s["bullets"]] == [HONEST_1["text"]]


def test_missing_verdict_fails_closed(facts):
    judge = FlaggingJudge(flag=set(), omit={0})
    cleaned, report = check_draft(draft([HONEST_1, HONEST_2]), facts, judge)
    assert [d["bullet_index"] for d in report["dropped_bullets"]] == [0]
    assert "no verdict" in report["dropped_bullets"][0]["reason"]


def test_supported_but_with_issue_is_dropped(facts):
    class Odd(SupportiveJudge):
        def judge(self, items, **kw):
            out = super().judge(items)
            out["verdicts"][0]["issue"] = "bigger_scope"
            return out

    _cleaned, report = check_draft(draft([HONEST_1]), facts, Odd())
    assert report["passed"] is False
    assert report["dropped_bullets"][0]["reason"].startswith("judge bigger_scope")


def _fact_text(facts, short):
    return facts[ids(R, short)[0]]["text"]


def test_ai_unavailable_keeps_only_verbatim_fact_text(facts):
    """Without the judge, only a cited fact's own words survive (the AI_PROVIDER=none path)."""
    verbatim = {"text": _fact_text(facts, "f100"), "fact_ids": ids(R, "f100")}
    judge = UnavailableJudge()
    result = run_honesty(draft([HONEST_1, LIE, verbatim]), facts, judge)
    assert judge.calls == 1
    assert result.notes == [JUDGE_SKIPPED_NOTE]
    assert result.judge_ran is False
    assert result.report["judge"] == []
    assert result.report["passed"] is True
    reasons = {d["bullet_index"]: d["reason"] for d in result.report["dropped_bullets"]}
    # The paraphrase is dropped (the reason says why), the lie by code, the fact text kept.
    assert reasons[0] == JUDGE_UNAVAILABLE_REASON
    assert reasons[1].startswith("stronger_verb")
    assert set(reasons) == {0, 1}
    kept = [b["text"] for s in result.draft["sections"] for b in s["bullets"]]
    assert kept == [verbatim["text"]]
    assert_report_shape(result.report)


def test_ai_unavailable_verbatim_match_folds_case_and_spaces(facts):
    text = "  " + _fact_text(facts, "f100").upper().replace(" ", "   ") + "  "
    line = {"text": text, "fact_ids": ids(R, "f37", "f100")}
    cleaned, report = check_draft(draft([line]), facts, UnavailableJudge())
    assert report["passed"] is True
    assert cleaned["sections"][0]["bullets"] == [line]


def test_ai_unavailable_drops_paraphrased_summary(facts):
    verbatim = {"text": _fact_text(facts, "f100"), "fact_ids": ids(R, "f100")}
    cleaned, report = check_draft(
        draft([verbatim], summary=GOOD_SUMMARY), facts, UnavailableJudge()
    )
    assert cleaned["summary"] is None
    assert report["passed"] is True
    assert report["dropped_bullets"][0]["bullet_index"] == -1
    assert report["dropped_bullets"][0]["reason"] == JUDGE_UNAVAILABLE_REASON


def test_no_provider_behaves_like_none(facts):
    cleaned, report = check_draft(draft([HONEST_1]), facts, None)
    assert report["passed"] is False and report["judge"] == []
    assert report["dropped_bullets"][0]["reason"] == JUDGE_UNAVAILABLE_REASON
    verbatim = {"text": _fact_text(facts, "f99"), "fact_ids": ids(R, "f99")}
    cleaned, report = check_draft(draft([verbatim]), facts, None)
    assert report["passed"] is True and report["dropped_bullets"] == []


class _InvalidJudge:
    name = "fake"

    def judge(self, items, **_kw):
        raise AIOutputInvalid("verdicts failed the schema twice")


class _BrokenJudge:
    name = "fake"

    def judge(self, items, **_kw):
        raise RuntimeError("boom")


@pytest.mark.parametrize(
    ("judge", "error"), [(_InvalidJudge(), AIOutputInvalid), (_BrokenJudge(), RuntimeError)]
)
def test_invalid_judge_output_propagates_not_skipped(facts, judge, error):
    """Bad output from a configured judge fails closed: it is never treated as 'judge skipped'."""
    with pytest.raises(error):
        check_draft(draft([HONEST_1]), facts, judge)


def test_citation_failures_drop_before_any_other_check(facts):
    unverified = dict(facts[ids(R, "f100")[0]], id="tmp-unverified", status="unverified")
    rejected = dict(facts[ids(R, "f100")[0]], id="tmp-rejected", status="rejected")
    facts = {**facts, "tmp-unverified": unverified, "tmp-rejected": rejected}
    bullets = [
        {"text": "Led everything with Terraform", "fact_ids": []},
        {"text": HONEST_2["text"], "fact_ids": ["tmp-unverified"]},
        {"text": HONEST_2["text"], "fact_ids": ["tmp-rejected"]},
        {"text": HONEST_2["text"], "fact_ids": ["nope"]},
        HONEST_1,
    ]
    judge = SupportiveJudge()
    cleaned, report = check_draft(draft(bullets), facts, judge)
    assert [(c["bullet_index"], c["rule"]) for c in report["code_checks"]] == [
        (0, "missing_fact_ids"),
        (1, "unverified_fact"),
        (2, "unverified_fact"),
        (3, "unverified_fact"),
    ]
    assert report["dropped_bullets"][0]["fact_ids"] == []
    assert [i["bullet_index"] for i in judge.calls[0]] == [4]
    assert report["passed"] is True


def test_unsupported_summary_becomes_null_and_report_still_passes(facts):
    judge = SupportiveJudge()
    cleaned, report = check_draft(draft([HONEST_1], summary=BAD_SUMMARY), facts, judge)
    assert cleaned["summary"] is None
    assert report["passed"] is True
    (dropped,) = report["dropped_bullets"]
    assert dropped["bullet_index"] == -1
    assert dropped["text"] == BAD_SUMMARY["text"]
    assert {c["bullet_index"] for c in report["code_checks"]} == {-1}
    assert_tailor_shape(cleaned)


def test_summary_flagged_by_judge_becomes_null(facts):
    judge = FlaggingJudge(flag={-1})
    cleaned, report = check_draft(draft([HONEST_1], summary=GOOD_SUMMARY), facts, judge)
    assert cleaned["summary"] is None
    assert report["passed"] is True
    assert [d["bullet_index"] for d in report["dropped_bullets"]] == [-1]


def test_good_summary_is_kept_unchanged(facts):
    judge = SupportiveJudge()
    cleaned, report = check_draft(draft([HONEST_1], summary=GOOD_SUMMARY), facts, judge)
    assert cleaned["summary"] == GOOD_SUMMARY
    assert report["dropped_bullets"] == []
    assert -1 in [i["bullet_index"] for i in judge.calls[0]]


def test_summary_without_ids_dropped(facts):
    summary = {"text": GOOD_SUMMARY["text"], "fact_ids": []}
    cleaned, report = check_draft(draft([HONEST_1], summary=summary), facts, SupportiveJudge())
    assert cleaned["summary"] is None
    assert report["code_checks"] == [
        {"bullet_index": -1, "rule": "missing_fact_ids", "detail": "The line cites no fact."}
    ]


def test_nothing_left_fails(facts):
    cleaned, report = check_draft(draft([LIE], summary=GOOD_SUMMARY), facts, SupportiveJudge())
    assert report["passed"] is False
    assert cleaned["sections"] == []
    assert_report_shape(report)


def test_empty_draft_fails(facts):
    cleaned, report = check_draft(draft([]), facts, SupportiveJudge())
    assert report["passed"] is False


def test_bullet_index_is_flattened_draft_position(facts):
    d = {
        "summary": None,
        "sections": [
            {"name": "Experience", "bullets": [HONEST_1, LIE]},
            {"name": "Projects", "bullets": [LIE, HONEST_2]},
        ],
        "selected_fact_ids": [],
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
    }
    cleaned, report = check_draft(d, facts, SupportiveJudge())
    assert [x["bullet_index"] for x in report["dropped_bullets"]] == [1, 2]
    assert [s["name"] for s in cleaned["sections"]] == ["Experience", "Projects"]


def test_empty_sections_removed(facts):
    d = {
        "summary": None,
        "sections": [
            {"name": "Experience", "bullets": [HONEST_1]},
            {"name": "Projects", "bullets": [LIE]},
        ],
        "selected_fact_ids": [],
        "keyword_coverage": {"covered": ["Java"], "missing": []},
        "gaps": [{"skill": "Go", "reason": "no verified fact mentions Go"}],
    }
    cleaned, _report = check_draft(d, facts, SupportiveJudge())
    assert [s["name"] for s in cleaned["sections"]] == ["Experience"]
    assert cleaned["keyword_coverage"] == d["keyword_coverage"]
    assert cleaned["gaps"] == d["gaps"]


def test_selected_fact_ids_keep_only_usable_facts(facts):
    facts = {**facts, "tmp": dict(facts[ids(R, "f99")[0]], id="tmp", status="unverified")}
    facts["priv"] = dict(facts[ids(R, "f99")[0]], id="priv", visibility="private")
    d = draft([HONEST_1], selected=[*ids(R, "f99", "f37"), "tmp", "priv", "ghost"])
    cleaned, _ = check_draft(d, facts, SupportiveJudge())
    assert cleaned["selected_fact_ids"] == ids(R, "f99", "f37")


def test_input_draft_not_mutated(facts):
    d = draft([HONEST_1, LIE], summary=BAD_SUMMARY)
    before = json.dumps(d, sort_keys=True)
    check_draft(d, facts, SupportiveJudge())
    assert json.dumps(d, sort_keys=True) == before


def test_lines_never_rewritten(facts):
    cleaned, _ = check_draft(draft([HONEST_1, HONEST_2]), facts, SupportiveJudge())
    assert cleaned["sections"][0]["bullets"] == [HONEST_1, HONEST_2]


def test_checked_at_is_utc_z(facts):
    now = datetime(2026, 12, 17, 9, 41, 12, tzinfo=UTC)
    result = run_honesty(draft([HONEST_1]), facts, SupportiveJudge(), now=now)
    assert result.report["checked_at"] == "2026-12-17T09:41:12Z"


def test_report_matches_json_schema(facts):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((SCHEMAS / "honesty_report.schema.json").read_text("utf-8"))
    tailor = json.loads((SCHEMAS / "tailor_output.schema.json").read_text("utf-8"))
    cleaned, report = check_draft(
        draft([HONEST_1, LIE, {"text": "x", "fact_ids": []}], summary=BAD_SUMMARY),
        facts,
        FlaggingJudge(flag={0}),
    )
    jsonschema.validate(report, schema)
    jsonschema.validate(cleaned, tailor)
