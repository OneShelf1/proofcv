"""evals/import_score.py and the shared scorer: invented facts fail the run."""

from __future__ import annotations

import importlib.util

import pytest

from app.importers.base import new_fact
from app.importers.scoring import score_source
from tests.importers.conftest import REPO_ROOT, FakeProvider, cdir, ground_truth


@pytest.fixture(scope="module")
def evalmod():
    path = REPO_ROOT / "evals" / "import_score.py"
    spec = importlib.util.spec_from_file_location("import_score", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bullet(text, quote, skills=()):
    return {
        "type": "bullet", "text": text, "organization": None, "title": None,
        "start_date": None, "end_date": None, "metrics": [], "skills": list(skills),
        "source_quote": quote, "confidence": 0.9,
    }  # fmt: skip


def test_passes_with_ai_off(evalmod, capsys):
    assert evalmod.main(["dev4y_rahul", "--provider", "none"]) == 0
    out = capsys.readouterr().out
    assert "linkedin" in out and "=> PASS" in out


def test_unknown_candidate_is_bad_usage(evalmod):
    assert evalmod.main(["nobody_here", "--provider", "none"]) == 2


def test_an_invented_fact_fails_the_eval(evalmod):
    # The quote really is in the braindump, but the answer key has no such claim: invented.
    invented = _bullet(
        "Led the payout reconciliation service", "Arjun (my lead) led it and did the design"
    )
    report = evalmod.run_candidate(cdir("dev4y_rahul"), FakeProvider([invented]))
    assert report["sources"]["braindump"]["invented"] == 1
    assert evalmod.failed(report)
    assert "INVENTED" in evalmod.render(report)


BRAINDUMP = "inputs/braindump.txt"


def _rahul_braindump_score(imported):
    gt = ground_truth("dev4y_rahul")
    text = (cdir("dev4y_rahul") / BRAINDUMP).read_text(encoding="utf-8")
    return score_source("braindump", imported, gt["facts"], text)


def _fact(raw):
    return new_fact(kind="braindump", **{k: v for k, v in raw.items() if k != "confidence"})


def test_a_tiny_quote_matches_no_answer_key_fact():
    # "the" is a span of many answer-key quotes; it must not count as finding any of them.
    tiny = _fact(_bullet("AWS Certified Solutions Architect Professional", "the"))
    score = _rahul_braindump_score([tiny])
    assert score.found == [] and len(score.invented) == 1


def test_a_skill_padded_fact_is_invented():
    real = "recon - i helped build the payout reconciliation service"
    padded = _fact(
        _bullet(
            "Helped build the payout reconciliation service",
            real,
            skills=["Kubernetes", "AWS"],
        )
    )
    honest = _fact(_bullet("Helped build the payout reconciliation service", real))
    assert len(_rahul_braindump_score([padded]).invented) == 1
    assert _rahul_braindump_score([honest]).invented == []


def test_an_inflated_rewording_is_invented():
    real = "recon - i helped build the payout reconciliation service"
    inflated = _fact(_bullet("Led and designed the payout reconciliation service end to end", real))
    assert len(_rahul_braindump_score([inflated]).invented) == 1


def test_one_imported_fact_finds_at_most_one_answer_key_fact():
    gt = [f for f in ground_truth("dev4y_rahul")["facts"] if f["source_file"] == BRAINDUMP]
    text = (cdir("dev4y_rahul") / BRAINDUMP).read_text(encoding="utf-8")
    one = _fact(_bullet(gt[0]["text"], gt[0]["source_quote"]))
    score = score_source("braindump", [one, one], gt, text)
    assert len(score.found) <= 2


def test_planted_lies_through_the_importer_fail_or_are_dropped(evalmod):
    lies = [
        _bullet("AWS Certified Solutions Architect Professional", "the"),
        _bullet(
            "Helped build the payout reconciliation service",
            "recon - i helped build the payout reconciliation service",
            skills=["Kubernetes", "AWS"],
        ),
    ]
    report = evalmod.run_candidate(cdir("dev4y_rahul"), FakeProvider(lies))
    braindump = report["sources"]["braindump"]
    # The tiny quote is dropped by code; the padded skills are stripped, so what is left is
    # an honest fact. Nothing invented reaches the score.
    assert braindump["invented"] == 0
    assert braindump["found"] <= 1
