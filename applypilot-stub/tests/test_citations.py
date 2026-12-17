from __future__ import annotations

import pytest

from applypilot.citations import (
    CitationError,
    check_citations,
    numbers_in,
    split_sentences,
    template_letter,
    verify_citations,
)

GOOD = """Dear Hiring Team,

I am writing to apply for this role.
Built a Python service that reconciled 12,000 daily payments for a lending startup [fact:f_101].
Cut report generation time from 40 minutes to 6 minutes by rewriting SQL queries [fact:f_102].

Thank you for your time and consideration.
Sincerely,
"""


def test_valid_letter_passes_and_returns_cited_ids(facts):
    assert verify_citations(GOOD, facts) == ["f_101", "f_102"]


def test_uncited_claim_is_rejected(facts):
    letter = GOOD + "I led a team of 10 engineers.\n"
    with pytest.raises(CitationError) as exc:
        verify_citations(letter, facts)
    assert any("without a fact citation" in p for p in exc.value.problems)
    assert any("I led a team of 10" in p for p in exc.value.problems)


def test_uncited_claim_sharing_a_line_with_a_cited_one_is_rejected(facts):
    letter = (
        "I also know Kubernetes. "
        "Helped build an open-source CLI that parses GST invoices [fact:f_103].\n"
    )
    problems, _ = check_citations(letter, facts)
    assert [p.sentence for p in problems] == ["I also know Kubernetes."]


def test_invented_number_is_rejected(facts):
    letter = "Built a Python service that reconciled 50,000 daily payments [fact:f_101].\n"
    with pytest.raises(CitationError) as exc:
        verify_citations(letter, facts)
    assert any("number 50000 is not in the cited facts" in p for p in exc.value.problems)


def test_number_from_a_different_fact_is_rejected(facts):
    # 40 is in f_102, but this sentence cites only f_101.
    letter = "Reconciled payments 40 times faster [fact:f_101].\n"
    problems, _ = check_citations(letter, facts)
    assert any("number 40" in p.reason for p in problems)


def test_number_supported_by_two_cited_facts_passes(facts):
    letter = "Reconciled 12,000 payments and cut a 40 minute report [fact:f_101][fact:f_102].\n"
    assert verify_citations(letter, facts) == ["f_101", "f_102"]


def test_unknown_fact_id_is_rejected(facts):
    letter = "Holds an AWS certification [fact:f_999].\n"
    problems, _ = check_citations(letter, facts)
    assert any("unknown fact id" in p.reason for p in problems)


def test_unverified_and_private_facts_are_rejected(facts):
    facts.append({"id": "f_200", "type": "bullet", "text": "Ran a meetup.", "status": "unverified"})
    facts.append(
        {"id": "f_201", "type": "bullet", "text": "Ran a club.", "status": "verified",
         "visibility": "private"}
    )
    letter = "Ran a meetup [fact:f_200].\nRan a club [fact:f_201].\n"
    reasons = [p.reason for p in check_citations(letter, facts)[0]]
    assert any("unverified" in r for r in reasons)
    assert any("private" in r for r in reasons)


def test_citation_must_end_the_sentence(facts):
    letter = "Built a Python service [fact:f_101] and also led the company.\n"
    problems, _ = check_citations(letter, facts)
    assert any("must end the sentence" in p.reason for p in problems)


def test_template_letter_uses_fact_text_verbatim_and_passes(resume, facts):
    letter = template_letter(resume, facts)
    for fact in facts[:3]:
        assert fact["text"].rstrip(".") in letter
    assert "[fact:f_104]" not in letter  # skill facts are not letter material
    assert verify_citations(letter, facts) == ["f_101", "f_102", "f_103"]


def test_template_cites_every_sentence_of_a_multi_sentence_fact(resume):
    facts = [
        {"id": "f_1", "type": "project", "status": "verified", "visibility": "resume",
         "text": "Shipped a GST invoice parser. It handles 3 invoice formats."}
    ]
    letter = template_letter(resume, facts)
    assert "Shipped a GST invoice parser [fact:f_1]." in letter
    assert "It handles 3 invoice formats [fact:f_1]." in letter
    assert verify_citations(letter, facts) == ["f_1"]


def test_split_sentences_keeps_decimals_together():
    assert split_sentences("Cut costs by 3.5 percent [fact:a]. Next one [fact:b].") == [
        "Cut costs by 3.5 percent [fact:a].",
        "Next one [fact:b].",
    ]


# ---- bypasses found in review: each must now be rejected ----------------------------------


def _reasons(letter, facts):
    return [p.reason for p in check_citations(letter, facts)[0]]


def test_a_missing_space_after_a_period_does_not_hide_a_claim(facts):
    letter = "I am an expert in Kubernetes.Built a Python service [fact:f_101].\n"
    problems, _ = check_citations(letter, facts)
    assert any(
        p.sentence == "I am an expert in Kubernetes." and "without a fact citation" in p.reason
        for p in problems
    )


def test_b_semicolon_clause_spelled_number_and_employer_are_caught(facts):
    letter = "Led a team of ten engineers at Google; built a Python service [fact:f_101].\n"
    problems, _ = check_citations(letter, facts)
    assert any(
        p.sentence.startswith("Led a team of ten") and "without a fact citation" in p.reason
        for p in problems
    )
    # The same claim with a citation is still caught: the number word and the employer.
    cited = "Led a team of ten engineers at Google [fact:f_101].\n"
    reasons = _reasons(cited, facts)
    assert "number 10 is not in the cited facts" in reasons
    assert "name/skill not in cited facts: Google" in reasons
    assert "name/skill not in cited facts: Led" in reasons


def test_c_spelled_out_big_number_with_inflated_verb_is_rejected(facts):
    letter = "Led a team of twelve thousand engineers [fact:f_101].\n"
    reasons = _reasons(letter, facts)
    # 12000 is in f_101 (payments, not people), so the inflated verb is what gives it away.
    assert "name/skill not in cited facts: Led" in reasons
    assert _reasons("Led a team of eleven engineers [fact:f_101].\n", facts)[0] == (
        "number 11 is not in the cited facts"
    )


def test_d_skills_not_in_the_cited_fact_are_rejected(facts):
    reasons = _reasons("Skills: Kubernetes, Rust, Go [fact:f_104].\n", facts)
    for name in ("Kubernetes", "Rust", "Go"):
        assert f"name/skill not in cited facts: {name}" in reasons


def test_lowercase_known_skill_is_rejected(facts):
    reasons = _reasons("Built a Python service on kubernetes [fact:f_101].\n", facts)
    assert "name/skill not in cited facts: kubernetes" in reasons


def test_e_citation_in_the_middle_is_rejected_even_with_one_at_the_end(facts):
    letter = (
        "Built a Python service [fact:f_101] and led AWS migration at Amazon [fact:f_103].\n"
    )
    assert "citation must end the sentence" in _reasons(letter, facts)


def test_names_from_the_cited_facts_pass(facts):
    letter = "Built a Python service at Kitebird Finance as Backend Engineer [fact:f_101].\n"
    assert verify_citations(letter, facts) == ["f_101"]


def test_fact_without_status_or_visibility_fails_closed(facts):
    facts.append({"id": "f_x", "type": "bullet", "text": "Led a team of 10."})
    facts.append(
        {"id": "f_y", "type": "bullet", "text": "Ran a meetup.", "status": "verified"}
    )
    reasons = _reasons("Led a team of 10 [fact:f_x].\nRan a meetup [fact:f_y].\n", facts)
    assert "[fact:f_x] fact status missing" in reasons
    assert "[fact:f_y] fact visibility missing" in reasons


def test_template_skips_facts_without_status(resume, facts):
    facts.insert(0, {"id": "f_x", "type": "bullet", "text": "Led a team of 10."})
    assert "[fact:f_x]" not in template_letter(resume, facts)


def test_template_letter_with_semicolons_and_dotted_names_passes(resume):
    facts = [
        {"id": "f_1", "type": "bullet", "status": "verified", "visibility": "resume",
         "text": "Built a Node.js API for 3 clinics; cut wait times by 2.5 hours."}
    ]
    letter = template_letter(resume, facts)
    assert "Built a Node.js API for 3 clinics [fact:f_1]." in letter
    assert verify_citations(letter, facts) == ["f_1"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a team of ten", {"10"}),
        ("twelve thousand engineers", {"12000"}),
        ("1.2 lakh merchants", {"120000"}),
        ("two crore rupees", {"20000000"}),
        ("a dozen services", {"12"}),
        ("twenty-five people", {"25"}),
        ("one hundred and five", {"105"}),
        ("12,000 and 12000", {"12000"}),
        ("3.5 percent", {"3.5"}),
        ("Node.js and Python", set()),
    ],
)
def test_numbers_in_reads_digits_and_words(text, expected):
    assert numbers_in(text) == expected


def test_split_sentences_splits_semicolons_and_glued_periods():
    assert split_sentences("Did A; did B. Did it.Then D [fact:x].") == [
        "Did A;",
        "did B.",
        "Did it.",
        "Then D [fact:x].",
    ]


def test_glued_period_after_a_capital_is_caught_by_the_name_check(facts):
    # "ASP.NET" style names stay whole, so "AWS.Built" is one token, and it is in no fact.
    letter = "I know AWS.Built a Python service [fact:f_101].\n"
    assert "name/skill not in cited facts: AWS.Built" in _reasons(letter, facts)
