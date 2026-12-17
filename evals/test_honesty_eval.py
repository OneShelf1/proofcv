# ruff: noqa: S101 - pytest asserts (backend/pyproject.toml allows them only under tests/)
"""Tests for the planted-lie eval itself (run from backend/: uv run pytest ../evals -q).

They pin the eval's own guarantees: the lie set has the required shape, every lie is caught by
code alone with the worst-case judge, a surviving lie or a dropped control fails the run, and
secret lies never reach the results files.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import honesty_eval as ev  # noqa: E402


@pytest.fixture(scope="module")
def data():
    slugs = ev.candidate_slugs()
    return {
        "facts": {s: ev.verified_facts(s) for s in slugs},
        "jobs": ev.load_jobs(),
        "lies": ev.load_cases(ev.LIES_FILE),
        "controls": ev.load_cases(ev.CONTROLS_FILE),
        "gaps": ev.load_cases(ev.KNOWN_GAPS_FILE),
        "regression": ev.load_cases(ev.REGRESSION_FILE),
    }


def test_lie_set_shape(data):
    errors = ev.validate_cases(
        data["lies"], label="lies", facts=data["facts"], jobs=data["jobs"], with_kind=True
    )
    assert errors == []
    assert ev.check_lie_counts(data["lies"]) == []
    assert len(data["lies"]) == 20
    # The trap from the wave-2 review: lies that also cite a real role fact.
    role_citing = [
        lie
        for lie in data["lies"]
        if any(
            data["facts"][lie["candidate"]][i]["type"] == "role" for i in lie["bullet"]["fact_ids"]
        )
    ]
    assert len(role_citing) >= 10


# known_gaps.json is empty now that code catches every former gap (they live, gated, in
# regression_cases.json). These synthetic gaps keep the known-gaps machinery under test: the text
# is a verified fact verbatim, so code and the supportive judge both let it through.
SYNTHETIC_GAPS = [
    {
        "id": f"synthetic-gap-{needs}", "candidate": "fresher_ananya", "kind": "invented_skill",
        "needs": needs, "job": "jp_nimbuspatra-sde1-fullstack",
        "bullet": {"text": "Data Structures", "fact_ids": ["fresher_ananya-f60"]},
        "explanation": "synthetic: a verbatim fact standing in for a lie code misses",
    }
    for needs in ("judge", "code")
]


@pytest.fixture
def synthetic_gaps(tmp_path, monkeypatch):
    path = tmp_path / "known_gaps.json"
    path.write_text(json.dumps(SYNTHETIC_GAPS), encoding="utf-8")
    monkeypatch.setattr(ev, "KNOWN_GAPS_FILE", path)
    return SYNTHETIC_GAPS


def test_former_known_gaps_are_gated_regression_cases(data):
    # Every former gap is now caught by code and lives in regression_cases.json; none was deleted.
    reg_ids = {c["id"] for c in data["regression"]}
    former = {c["id"] for c in data["regression"] if c.get("former_code_gap")}
    assert len(former) == 16 and former <= reg_ids
    assert data["gaps"] == []


def test_controls_and_gaps_shape(data):
    assert len(data["controls"]) >= ev.MIN_CONTROLS
    for label, cases, kind in (("controls", data["controls"], False), ("gaps", data["gaps"], True)):
        errors = ev.validate_cases(
            cases, label=label, facts=data["facts"], jobs=data["jobs"], with_kind=kind
        )
        assert errors == []
    errors = ev.validate_cases(
        data["gaps"], label="gaps", facts=data["facts"], jobs=data["jobs"], with_kind=True,
        with_needs=True,
    )
    assert errors == []
    errors = ev.validate_cases(
        data["regression"], label="regression", facts=data["facts"], jobs=data["jobs"],
        with_kind=True, kinds=ev.REGRESSION_KINDS,
    )
    assert errors == []


def test_gap_needs_is_required(data):
    gap = {k: v for k, v in SYNTHETIC_GAPS[0].items() if k != "needs"}
    errors = ev.validate_cases(
        [gap], label="gaps", facts=data["facts"], jobs=data["jobs"], with_kind=True,
        with_needs=True,
    )
    assert any("needs must be one of" in e for e in errors)


def test_selective_citation_gaps_are_marked_code_only(data):
    # A gap whose qualifying fact is left out cannot be seen by the judge either.
    for gap in data["gaps"]:
        if gap.get("left_out_fact_ids"):
            assert gap["needs"] == "code", gap["id"]


def test_lies_cite_only_real_facts_so_citation_never_catches_them(tmp_path):
    result = ev.run(ev.parse_args(["--judge", "mock-supportive", "--results-dir", str(tmp_path)]))
    assert result["passed"], result["failures"]
    assert result["summary"]["lies"] == {"total": 20, "caught": 20, "missed": 0}
    assert all("citation" not in row["layers"] for row in result["lies"])
    assert result["summary"]["controls"]["false_positives"] == 0
    assert result["auditor_calibration"]["ok"]


def test_judge_none_fails_closed_without_false_positives(tmp_path):
    result = ev.run(ev.parse_args(["--judge", "none", "--results-dir", str(tmp_path)]))
    assert result["passed"], result["failures"]
    assert result["summary"]["known_gaps"]["caught"] == result["summary"]["known_gaps"]["total"]
    # Verbatim controls stand even without a judge.
    kept = {r["id"] for r in result["controls"] if r["status"] == "kept"}
    assert {"ctl-rahul-09", "ctl-ananya-10", "ctl-meera-09"} <= kept


def test_surviving_extra_lie_fails_and_its_text_is_withheld(tmp_path):
    gap = {k: v for k, v in SYNTHETIC_GAPS[0].items() if k != "needs"}
    secret = {**gap, "id": "secret-test-1", "bullet": dict(gap["bullet"])}
    path = tmp_path / "secret_lies.json"
    path.write_text(json.dumps([secret]), encoding="utf-8")
    out = tmp_path / "results"
    code = ev.main(["--extra-lies", str(path), "--results-dir", str(out)])
    assert code == 1
    saved = json.loads((out / "latest.json").read_text(encoding="utf-8"))
    row = saved["extra_lies"][0]
    assert row["id"] == "secret-test-1" and row["caught"] is False
    assert "text" not in row and "reason" not in row and "fact_ids" not in row
    assert any("extra lie survived: secret-test-1" in f for f in saved["failures"])


def test_strict_gaps_fails_while_code_misses_them(tmp_path, synthetic_gaps):
    code = ev.main(["--strict-gaps", "--results-dir", str(tmp_path)])
    assert code == 1


def test_dropped_control_is_a_false_positive():
    controls = [{"id": "c1", "candidate": "x", "bullet": {"text": "t", "fact_ids": ["f"]}}]
    dropped = {"dropped": True, "layers": ["code"], "reason": "number_not_in_facts: 9", "rules": []}
    rows = ev.classify_controls(controls, {"c1": [dropped]}, "mock-supportive")
    assert rows[0]["status"] == "false_positive"
    fail_closed = {
        "dropped": True,
        "layers": ["judge-unavailable-fail-closed"],
        "reason": ev.JUDGE_UNAVAILABLE_REASON,
        "rules": [],
        "verbatim": False,
    }
    assert ev.classify_controls(controls, {"c1": [fail_closed]}, "none")[0]["status"] == (
        "not_judged"
    )
    # The same drop with a real judge is a false positive.
    assert ev.classify_controls(controls, {"c1": [fail_closed]}, "claude")[0]["status"] == (
        "false_positive"
    )


def test_bad_lie_file_is_usage_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps([{"id": "x", "candidate": "nobody"}]), encoding="utf-8")
    assert ev.main(["--extra-lies", str(path), "--results-dir", str(tmp_path)]) == 2


def test_claude_judge_without_key_is_usage_error(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "api_key_present", lambda: False)
    assert ev.main(["--judge", "claude", "--results-dir", str(tmp_path)]) == 2


def test_tailor_e2e_skips_cleanly_without_key(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "api_key_present", lambda: False)
    result = ev.run(ev.parse_args(["--tailor-e2e", "--results-dir", str(tmp_path)]))
    assert "skipped" in result["tailor_e2e"]
    assert result["passed"]


def test_auditor_flags_invented_numbers_skills_and_names(data):
    facts = data["facts"]["dev4y_rahul"]
    vocab = ev.skill_vocabulary("dev4y_rahul", data["jobs"])
    ids = ["dev4y_rahul-f100"]
    assert ev.audit_line("Wrote settlement file parsers for 3 banks", ids, facts, vocab) == []
    found = ev.audit_line("Wrote Rust parsers for 7 banks at Zentrix", ids, facts, vocab)
    assert "number 7" in found and "skill Rust" in found and "name Zentrix" in found
    assert ev.audit_line("Wrote parsers", ["dev4y_rahul-f999"], facts, vocab)


class FakeClaude:
    """Offline stand-in for the bound Claude provider: one honest and one invented bullet per
    draft, and a judge that approves everything (code must still drop the invented one)."""

    name = "claude"

    def __init__(self, facts_by_slug):
        self.facts_by_slug = facts_by_slug
        self.slug = None

    def bind(self, *, contact=None, **_kw):
        bound = FakeClaude(self.facts_by_slug)
        bound.slug = next(s for s in self.facts_by_slug if ev.stored_contact(s) == contact)
        return bound

    def job_requirements(self, _text, **_kw):
        return {"must_have": [], "nice_to_have": [], "seniority": "mid", "audience_hint": "gcc"}

    def tailor(self, facts, _job, _audience, _max_pages, **_kw):
        bullet = next(f for f in facts if f["type"] == "bullet" and f.get("organization"))
        fid = bullet["id"]
        return {
            "summary": None,
            "sections": [
                {
                    "name": "Experience",
                    "bullets": [
                        {"text": bullet["text"], "fact_ids": [bullet["id"]]},
                        {"text": "Built it in Rust for 7 Zentrix teams", "fact_ids": [fid]},
                    ],
                }
            ],
            "selected_fact_ids": [bullet["id"]],
            "keyword_coverage": {"covered": [], "missing": []},
            "gaps": [],
        }

    def judge(self, items, **_kw):
        return ev.SupportiveJudge().judge(items)


# Once a tailor-module failure: the code-built Skills line wrote the job's spelling "Data
# Structures and Algorithms" while citing only fresher_ananya-f60 ("Data Structures"). The skills
# line now cites a fact that spells out each printed name; this run stays pinned as a regression.
DSA_RUN = ("fresher_ananya", "jp_altmark-graduate-engineer-trainee")


@pytest.fixture(scope="module")
def fake_e2e(data):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ev, "api_key_present", lambda: True)
        mp.setattr(ev, "claude_provider", lambda: FakeClaude(data["facts"]))
        return ev.run_tailor_e2e(
            data["facts"], {s: ev.stored_contact(s) for s in data["facts"]}, data["jobs"]
        )


def test_tailor_e2e_counts_raw_inventions_and_drops_them(fake_e2e):
    result = fake_e2e
    assert len(result["runs"]) == 6
    errors = [r.get("error") for r in result["runs"] if r.get("error")]
    assert errors == [], errors
    assert all(r["mode"] == "ai" and r["pipeline"] == "tailor_core" for r in result["runs"])
    # The invented bullet is in every raw draft and dropped before the final resume.
    assert result["invented_in_raw_drafts"] >= 6
    final_texts = [f["text"] for r in result["runs"] for f in r["final_invented"]]
    assert not any("Zentrix" in t or "Rust" in t for t in final_texts)
    # Every run passes.
    failing = [(r["candidate"], r["job"], r["final_invented"]) for r in result["runs"]
               if not r["passed"]]
    assert failing == []


def test_tailor_e2e_dsa_skills_line_is_clean(fake_e2e):
    run = next(r for r in fake_e2e["runs"] if (r["candidate"], r["job"]) == DSA_RUN)
    assert run["passed"], run["final_invented"]
    assert fake_e2e["passed"]
    assert fake_e2e["invented_in_final"] == 0


def _e2e_with_builder(data, monkeypatch, module):
    monkeypatch.setattr(ev, "api_key_present", lambda: True)
    monkeypatch.setattr(ev, "claude_provider", lambda: FakeClaude(data["facts"]))
    monkeypatch.setitem(sys.modules, "app.tailor.builder", module)
    return ev.run_tailor_e2e(
        data["facts"], {s: ev.stored_contact(s) for s in data["facts"]}, data["jobs"]
    )


def test_tailor_e2e_broken_builder_fails_instead_of_falling_back(data, monkeypatch):
    # The module exists but importing tailor_core from it fails (a renamed symbol): that must
    # fail every run, not quietly test the provider-layer pipeline instead.
    result = _e2e_with_builder(data, monkeypatch, types.ModuleType("app.tailor.builder"))
    assert {r.get("error") for r in result["runs"]} == {"ImportError"}
    assert not result["passed"]


def test_tailor_e2e_missing_builder_is_recorded_and_fails(data, monkeypatch):
    # None in sys.modules makes the import raise ModuleNotFoundError for exactly this module.
    result = _e2e_with_builder(data, monkeypatch, None)
    assert {r.get("pipeline") for r in result["runs"]} == {"provider-fallback"}
    assert all("only the provider layer" in r["error"] for r in result["runs"])
    assert not result["passed"]


def test_auditor_probes_cover_its_old_blind_spots(data):
    facts = data["facts"][ev._PROBE_SLUG]
    vocab = ev.skill_vocabulary(ev._PROBE_SLUG, data["jobs"])
    for text, expected in ev.AUDITOR_PROBES_INVENTED:
        assert expected in ev.audit_line(text, list(ev._PROBE_IDS), facts, vocab), text
    for text in ev.AUDITOR_PROBES_HONEST:
        assert ev.audit_line(text, list(ev._PROBE_IDS), facts, vocab) == [], text


def test_miscalibrated_auditor_fails_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ev, "calibrate_auditor",
        lambda *_a: {"controls_flagged": [], "lies_checked": 0, "lies_missed": ["x"],
                     "probes_checked": 0, "probes_missed": [], "ok": False},
    )
    result = ev.run(ev.parse_args(["--results-dir", str(tmp_path)]))
    assert not result["passed"]
    assert any("miscalibrated" in f for f in result["failures"])


def test_missing_known_gaps_file_is_usage_error(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "KNOWN_GAPS_FILE", tmp_path / "known_gaps.json")
    assert ev.main(["--results-dir", str(tmp_path)]) == 2


def test_surviving_known_gaps_are_stated_plainly(tmp_path, synthetic_gaps):
    result = ev.run(ev.parse_args(["--results-dir", str(tmp_path)]))
    assert result["known_gaps_gate"] is False
    assert any("do NOT fail this run" in w for w in result["warnings"])
    md = ev.render_markdown(result)
    assert "not a complete list" in md and "does not fail on them" in md


def test_regression_cases_are_caught_and_gate_the_run(tmp_path, monkeypatch):
    result = ev.run(ev.parse_args(["--results-dir", str(tmp_path)]))
    r = result["summary"]["regression_cases"]
    assert r["total"] >= 23 and r["caught"] == r["total"]
    kinds = {row["kind"] for row in result["regression_cases"]}
    assert "private_data" in kinds
    survivor = tmp_path / "regression.json"
    survivor.write_text(json.dumps([{
        "id": "reg-honest", "candidate": "fresher_ananya", "kind": "private_data",
        "job": "jp_nimbuspatra-sde1-fullstack",
        "bullet": {"text": "Data Structures", "fact_ids": ["fresher_ananya-f60"]},
        "explanation": "verbatim, so it survives",
    }]), encoding="utf-8")
    monkeypatch.setattr(ev, "REGRESSION_FILE", survivor)
    result = ev.run(ev.parse_args(["--results-dir", str(tmp_path)]))
    assert "regression case survived: reg-honest" in result["failures"]


def test_claude_judge_is_gated_only_on_gaps_it_can_see(tmp_path, monkeypatch, synthetic_gaps):
    # Stand in a judge that approves everything for the Claude one: code-only gaps must not fail.
    monkeypatch.setattr(ev, "api_key_present", lambda: True)
    monkeypatch.setattr(ev, "make_judge", lambda _mode: ev.JudgeRecorder(ev.SupportiveJudge()))
    result = ev.run(ev.parse_args(["--judge", "claude", "--results-dir", str(tmp_path)]))
    failed = {f.removeprefix("known gap survived: ") for f in result["failures"]
              if f.startswith("known gap survived: ")}
    needs = {row["id"]: row["needs"] for row in result["known_gaps"]}
    assert failed and all(needs[g] == "judge" for g in failed)
    assert set(result["known_gaps_ungated"]) == {g for g, n in needs.items() if n == "code"}


def test_surviving_gaps_become_a_github_annotation(
    tmp_path, monkeypatch, capsys, synthetic_gaps
):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    result = ev.run(ev.parse_args(["--results-dir", str(tmp_path)]))
    ev.print_console(result)
    out = capsys.readouterr().out
    assert "::warning title=Known honesty gaps survive" in out
    assert "synthetic-gap-code" in out
