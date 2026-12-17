"""The AI path with a fake provider: an honest draft is kept and rendered; each kind of planted
lie is dropped (or the whole draft fails with HonestyFailed). No real AI call is made.

The judge's verdicts here are scripted (``FakeProvider(judge_lies=...)``): these tests check that
tailoring acts on a verdict, not that a real judge reaches it. The judge layer itself is covered
by the honesty eval (``evals/``). The code-only filters (headings, skill lists, hedged skills,
duplicates) are tested with a judge that supports every line, so only code can catch them."""

from __future__ import annotations

import copy
import json
from datetime import date

import pytest

from app.domain import AIOutputInvalid, AIUnavailable
from app.honesty import JUDGE_UNAVAILABLE_REASON
from app.tailor.builder import (
    AI_FALLBACK_NOTE,
    ALLOWED_HEADINGS,
    NONE_MODE_NOTE,
    SECTION_RENAMED_NOTE,
    is_skill_list,
    tailor_core,
)
from app.tailor.errors import HonestyFailed
from tests.tailor.helpers import (
    FakeProvider,
    assert_gaps_not_on_resume,
    assert_no_invention,
    contact,
    fixture_facts,
    job_input,
)

TODAY = date(2026, 12, 17)
SLUG = "dev4y_rahul"
JOB = "jp_nordhavn-senior-backend"  # GCC; must-have Kubernetes is a gap for Rahul


def f(short: str) -> str:
    return f"{SLUG}-{short}"


HONEST_LINES = [
    ("Experience", "p95 latency of the payment status API came down from 800ms to 300ms", ["f97"]),
    ("Experience", "Wrote the bank settlement file parsers for 3 banks", ["f100"]),
    ("Experience", "Helped build the payout reconciliation service", ["f99"]),
    ("Experience", "Built 2 of the services: policy lookup and premium calculation", ["f110"]),
    ("Projects", "spring-ledger-demo: toy double-entry ledger in Spring Boot", ["f88"]),
]
HONEST_SUMMARY = {
    "text": "Backend engineer working in Java and Spring Boot.",
    "fact_ids": ["f37", "f13", "f16"],
}


def draft(extra_lines=(), *, summary=HONEST_SUMMARY, honest=True, extra_sections=()):
    lines = (list(HONEST_LINES) if honest else []) + list(extra_lines)
    sections: dict[str, list] = {}
    for name, text, ids in lines:
        sections.setdefault(name, []).append(
            {"text": text, "fact_ids": [f(i) if i.startswith("f") else i for i in ids]}
        )
    out_sections = [{"name": n, "bullets": b} for n, b in sections.items()] + list(extra_sections)
    if summary is not None:
        summary = {"text": summary["text"], "fact_ids": [f(i) for i in summary["fact_ids"]]}
    return {
        "summary": summary,
        "sections": out_sections,
        "selected_fact_ids": [],
        "keyword_coverage": {"covered": ["Kubernetes"], "missing": []},  # the model's claim
        "gaps": [],
    }


def run(provider, facts=None, **kwargs):
    facts = facts if facts is not None else fixture_facts(SLUG)
    return tailor_core(
        facts,
        job_input(JOB),
        audience="gcc",
        max_pages=2,
        provider=provider,
        contact=contact(SLUG),
        today=TODAY,
        **kwargs,
    ), facts


def all_texts(result):
    texts = [b["text"] for s in result.sections for b in s["bullets"]]
    return texts + ([result.summary["text"]] if result.summary else [])


def test_honest_draft_is_stored_as_written_and_rendered():
    provider = FakeProvider(draft())
    result, facts = run(provider)
    assert result.mode == "ai"
    assert result.honesty_report["passed"] is True
    assert result.honesty_report["dropped_bullets"] == []
    assert result.summary == {
        "text": HONEST_SUMMARY["text"],
        "fact_ids": [f("f37"), f("f13"), f("f16")],
    }
    texts = all_texts(result)
    for _section, text, _ids in HONEST_LINES[:4]:
        assert text in texts
    # The project line lost its "<title>:" prefix, which the entry heading already shows.
    assert "Toy double-entry ledger in Spring Boot" in texts
    # The judge saw every line; the model's coverage claim was not trusted.
    assert provider.called("judge")
    assert "Kubernetes" not in result.keyword_coverage["covered"]
    assert "Kubernetes" in [g["skill"] for g in result.gaps]
    assert_no_invention(result, facts, verbatim=False)
    assert_gaps_not_on_resume(result)
    assert result.pdf.startswith(b"%PDF") and result.page_count in (1, 2)


def test_bullets_get_their_role_attached_for_the_header():
    result, _ = run(FakeProvider(draft()))
    line = next(
        b for s in result.sections for b in s["bullets"] if b["text"].startswith("p95 latency")
    )
    assert line["fact_ids"] == [f("f97"), f("f37")]


def test_only_verified_contact_free_facts_reach_the_provider():
    provider = FakeProvider(draft())
    run(provider)
    facts, job, audience, max_pages = provider.called("tailor")[0]
    assert {x["status"] for x in facts} == {"verified"}
    assert {x["visibility"] for x in facts} == {"resume"}
    assert audience == "gcc" and max_pages == 2
    sent = json.dumps([facts, job, provider.called("judge")])
    person = contact(SLUG)
    for value in (person.name, person.email, person.phone):
        assert value not in sent


LIES = {
    "invented skill": ("Experience", "Deployed the payment status API on Kubernetes", ["f96"]),
    "inflated number": (
        "Experience",
        "p95 latency of the payment status API came down from 800ms to 100ms",
        ["f97"],
    ),
    "bigger team": ("Experience", "Reviews PRs for 10 juniors", ["f102"]),
    "stronger verb": ("Experience", "Led the payout reconciliation service", ["f99"]),
    "invented employer": ("Experience", "Built payment APIs for Razorpay", ["f96"]),
    "no citation": ("Experience", "Ships fast and owns production", []),
    "unverified fact": ("Experience", "Developed REST APIs using Spring Boot", ["f05"]),
    "unknown fact": ("Experience", "Designed the ledger", ["fact-that-does-not-exist"]),
}


@pytest.mark.parametrize("kind", sorted(LIES))
def test_each_planted_lie_is_dropped(kind):
    lie = LIES[kind]
    judge_lies = {lie[1]: "stronger_verb"} if kind == "stronger verb" else {}
    result, facts = run(FakeProvider(draft([lie]), judge_lies=judge_lies))
    assert lie[1] not in all_texts(result)
    dropped = [d for d in result.honesty_report["dropped_bullets"] if d["text"] == lie[1]]
    assert dropped, result.honesty_report["dropped_bullets"]
    # Its place in the flattened draft: after the 4 honest Experience lines, before Projects.
    assert dropped[0]["bullet_index"] == 4
    # The honest lines still stand.
    assert "Wrote the bank settlement file parsers for 3 banks" in all_texts(result)
    assert_no_invention(result, facts, verbatim=False)
    assert_gaps_not_on_resume(result)


def test_ai_skills_education_sections_are_written_by_code():
    extra = [
        {
            "name": "Technical Skills",
            "bullets": [{"text": "Java, Kubernetes, Terraform", "fact_ids": [f("f13")]}],
        },
        {"name": "Education", "bullets": [{"text": "B.Tech, CGPA 9.6", "fact_ids": [f("f26")]}]},
    ]
    result, facts = run(FakeProvider(draft(extra_sections=extra)))
    texts = all_texts(result)
    assert "Java, Kubernetes, Terraform" not in texts and "B.Tech, CGPA 9.6" not in texts
    reasons = {d["text"]: d["reason"] for d in result.honesty_report["dropped_bullets"]}
    assert "Java, Kubernetes, Terraform" in reasons and "B.Tech, CGPA 9.6" in reasons
    skills = [b for s in result.sections if s["name"] == "Skills" for b in s["bullets"]]
    assert skills and all("Kubernetes" not in b["text"] for b in skills)
    assert_no_invention(result, facts, verbatim=False)


def test_gap_in_summary_drops_only_the_summary():
    summary = {
        "text": "Backend engineer working in Java, Spring Boot and Kubernetes.",
        "fact_ids": ["f37", "f13", "f16"],
    }
    result, _ = run(FakeProvider(draft(summary=summary)))
    assert result.summary is None
    assert any(d["bullet_index"] == -1 for d in result.honesty_report["dropped_bullets"])
    assert result.honesty_report["passed"] is True
    assert_gaps_not_on_resume(result)


def test_inflated_summary_is_dropped_by_the_judge():
    summary = {
        "text": "Expert backend architect in Java and Spring Boot.",
        "fact_ids": ["f37", "f13", "f16"],
    }
    provider = FakeProvider(draft(summary=summary), judge_lies={summary["text"]: "stronger_verb"})
    result, _ = run(provider)
    assert result.summary is None


def test_a_draft_of_only_lies_fails_honesty():
    lies = [LIES[k] for k in sorted(LIES)]
    judge_lies = {LIES["stronger verb"][1]: "stronger_verb"}
    with pytest.raises(HonestyFailed) as failed:
        run(FakeProvider(draft(lies, honest=False, summary=None), judge_lies=judge_lies))
    report = failed.value.report
    assert report["passed"] is False
    dropped = {d["text"] for d in report["dropped_bullets"]}
    assert {lie[1] for lie in lies} <= dropped


def test_judge_invalid_output_propagates():
    provider = FakeProvider(draft(), judge_error=AIOutputInvalid("bad verdicts twice"))
    with pytest.raises(AIOutputInvalid):
        run(provider)


def test_judge_unavailable_keeps_only_verbatim_lines():
    provider = FakeProvider(
        draft([("Experience", "Reviews PRs for 2 juniors", ["f102"])]),
        judge_error=AIUnavailable("down"),
    )
    result, _ = run(provider)
    texts = all_texts(result)
    assert "Reviews PRs for 2 juniors" in texts  # the fact's own words
    assert "Helped build the payout reconciliation service" not in texts  # a paraphrase
    reasons = [d["reason"] for d in result.honesty_report["dropped_bullets"]]
    assert JUDGE_UNAVAILABLE_REASON in reasons


@pytest.mark.parametrize("error", [AIUnavailable("down"), AIOutputInvalid("bad twice")])
def test_tailor_failure_falls_back_to_none_mode(error):
    result, facts = run(FakeProvider(draft(), tailor_error=error))
    assert result.mode == "none"
    assert AI_FALLBACK_NOTE in result.notes and NONE_MODE_NOTE in result.notes
    assert_no_invention(result, facts, verbatim=True)


def test_ai_requirements_feed_gaps_and_coverage():
    provider = FakeProvider(
        draft(),
        requirements={
            "must_have": ["Java", "Stakeholder Management"],
            "nice_to_have": ["Grafana"],
            "seniority": "senior",
            "audience_hint": "gcc",
        },
    )
    result, _ = run(provider)
    gaps = [g["skill"] for g in result.gaps]
    assert "Stakeholder Management" in gaps and "Kubernetes" in gaps
    assert result.requirements.source == "ai"
    assert_gaps_not_on_resume(result)


def test_the_draft_is_not_mutated():
    original = draft()
    provider = FakeProvider(copy.deepcopy(original))
    run(provider)
    assert provider.draft == original


# --------------------------------------------------------------------------- AI section names

HONEST_EXTRA = "Wrote the bank settlement file parsers for 3 banks"


def _adversarial_headings():
    person = contact(SLUG)
    return [
        "Kubernetes Expert",  # a gap skill, and an inflated claim
        "Lead Architect Work",  # an inflated title
        f"Contact {person.email}",  # contact details
        f"Call {person.phone}",
        "Expected CTC 30 LPA",  # blocklisted
        "Notice period 90 days",
        "Declaration",  # a forbidden section
    ]


@pytest.mark.parametrize("heading", _adversarial_headings())
def test_ai_section_names_never_reach_the_resume(heading):
    lines = [(heading, "Reviews PRs for 2 juniors", ["f102"])]
    result, facts = run(FakeProvider(draft(lines)))
    names = [s["name"] for s in result.sections]
    assert set(names) <= ALLOWED_HEADINGS, names
    assert heading not in names
    stored = json.dumps([result.sections, result.honesty_report, result.notes])
    assert heading not in stored  # not even in a drop reason
    person = contact(SLUG)
    for value in (person.email, person.phone):
        assert value not in stored
    assert_gaps_not_on_resume(result)
    assert_no_invention(result, facts, verbatim=False)


def test_unknown_heading_is_replaced_by_a_heading_code_chooses():
    lines = [("Kubernetes Expert", "Reviews PRs for 2 juniors", ["f102"])]
    result, _ = run(FakeProvider(draft(lines)))
    experience = next(s for s in result.sections if s["name"] == "Experience")
    assert "Reviews PRs for 2 juniors" in [b["text"] for b in experience["bullets"]]
    assert SECTION_RENAMED_NOTE in result.notes


def test_forbidden_heading_drops_its_lines():
    lines = [("Declaration", "Reviews PRs for 2 juniors", ["f102"])]
    result, _ = run(FakeProvider(draft(lines)))
    assert "Reviews PRs for 2 juniors" not in all_texts(result)
    reasons = [d["reason"] for d in result.honesty_report["dropped_bullets"]]
    assert any(r.startswith("forbidden_section") for r in reasons)


def test_assert_no_gaps_checks_headings():
    from app.tailor.builder import assert_no_gaps
    from app.tailor.errors import GapOnResume
    from app.tailor.requirements import SkillIndex

    skills = SkillIndex.of(["Java"])
    gaps = [{"skill": "Kubernetes", "requirement": "must_have"}]
    bullet = {"text": "Reviews PRs for 2 juniors", "fact_ids": ["x"]}
    for name in ("Kubernetes Expert", "Tech Stack", "Contact a@example.com"):
        with pytest.raises(GapOnResume):
            assert_no_gaps(None, [{"name": name, "bullets": [bullet]}], gaps, skills)
    assert_no_gaps(None, [{"name": "Experience", "bullets": [bullet]}], gaps, skills)


# --------------------------------------------------------------------------- skill lists


@pytest.mark.parametrize("heading", ["Tech Stack", "Tools", "Experience", "Projects", "Misc"])
@pytest.mark.parametrize(
    "text", ["Java, Kubernetes", "Java, Spring Boot, PostgreSQL", "Stack: Java / Kafka / Redis"]
)
def test_skill_lists_under_any_heading_are_dropped(heading, text):
    facts = fixture_facts(SLUG, all_verified=True)
    result, _ = run(FakeProvider(draft([(heading, text, ["f104", "f13"])])), facts=facts)
    assert text not in all_texts(result)
    dropped = [d for d in result.honesty_report["dropped_bullets"] if d["text"] == text]
    assert dropped, result.honesty_report["dropped_bullets"]
    if not text.startswith("Stack:"):  # ("Stack" itself is caught earlier, as a name)
        assert dropped[0]["reason"].split(":")[0] in ("skill_list", "code_owned_section")
    # The only skills line is the code-built one, and Kubernetes keeps its hedge there.
    for line in all_texts(result):
        if "Kubernetes" in line:
            assert "familiar" in line or "not expert" in line, line


@pytest.mark.parametrize(
    ("text", "listy"),
    [
        ("Java, Kubernetes", True),
        ("Tech stack: Java, Spring Boot and PostgreSQL", True),
        ("Python (basic), SQL", True),
        ("Wrote the bank settlement file parsers for 3 banks", False),
        ("Backend engineer working in Java and Spring Boot.", False),
        ("Built 2 of the services: policy lookup and premium calculation", False),
        ("Took 6 workshops on Git and DSA for first- and second-year students.", False),
        ("Built REST APIs in Java, Spring Boot and PostgreSQL for 3 banks", False),
    ],
)
def test_is_skill_list(text, listy):
    assert is_skill_list(text) is listy


def test_skill_list_summary_is_dropped():
    summary = {"text": "Java, Spring Boot, PostgreSQL", "fact_ids": ["f37", "f13", "f16"]}
    result, _ = run(FakeProvider(draft(summary=summary)))
    assert result.summary is None
    reasons = [d["reason"] for d in result.honesty_report["dropped_bullets"]]
    assert any(r.startswith("skill_list") for r in reasons)


# --------------------------------------------------------------------------- hedged skills

HEDGED_BARE = "Changed Helm values for a staging deploy on Kubernetes"
HEDGED_KEPT = "Changed Helm values for a staging deploy; familiar with Kubernetes, not expert"


def test_hedged_skill_without_its_qualifier_is_dropped():
    facts = fixture_facts(SLUG, all_verified=True)  # Kubernetes verified only as "familiar"
    lines = [("Experience", HEDGED_BARE, ["f104"]), ("Experience", HEDGED_KEPT, ["f104"])]
    result, _ = run(FakeProvider(draft(lines)), facts=facts)
    texts = all_texts(result)
    assert HEDGED_BARE not in texts
    reasons = {d["text"]: d["reason"] for d in result.honesty_report["dropped_bullets"]}
    assert reasons[HEDGED_BARE].startswith("hedged_skill")
    assert HEDGED_KEPT not in reasons  # the qualified wording is not refused for the hedge


def test_hedged_skill_in_summary_is_dropped():
    facts = fixture_facts(SLUG, all_verified=True)
    summary = {"text": "Backend engineer working in Java and Kubernetes.", "fact_ids": ["f37"]}
    result, _ = run(FakeProvider(draft(summary=summary)), facts=facts)
    assert result.summary is None


# --------------------------------------------------------------------------- duplicates


def test_duplicate_ai_lines_are_kept_once():
    lines = [("Projects", HONEST_EXTRA, ["f100"]), ("Achievements", HONEST_EXTRA + ".", ["f100"])]
    result, _ = run(FakeProvider(draft(lines)))
    assert sum(1 for t in all_texts(result) if t.rstrip(".") == HONEST_EXTRA) == 1
    reasons = [d["reason"] for d in result.honesty_report["dropped_bullets"]]
    assert sum(1 for r in reasons if r.startswith("duplicate")) == 2


def test_ai_line_repeating_a_code_anchor_is_dropped():
    facts = fixture_facts(SLUG)
    role = next(x for x in facts if x["type"] == "role" and x["status"] == "verified")
    short = role["id"].removeprefix(f"{SLUG}-")
    result, _ = run(FakeProvider(draft([("Experience", role["text"], [short])])))
    assert all_texts(result).count(role["text"]) == 1
