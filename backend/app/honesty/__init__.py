"""Honesty checks for resume lines (layers 2 to 4 of CLAUDE.md "Making invention hard").

- :func:`run_code_checks`: deterministic citation, number, skill and name rules, returning
  honesty_report ``code_checks`` items.
- :func:`run_inflation_checks`: the cheap code pre-judge (stronger verb, proficiency,
  achievement and expired-certification ladders).
- :func:`check_draft`: everything above plus the provider's judge on a tailor draft.
"""

from app.honesty.checker import (
    JUDGE_SKIPPED_NOTE,
    JUDGE_UNAVAILABLE_REASON,
    HonestyResult,
    check_draft,
    is_verbatim,
    run_honesty,
)
from app.honesty.numbers import extract_claims, extract_numbers, fact_numbers, unsupported_numbers
from app.honesty.rules import (
    RULES,
    claimed_titles,
    is_usable_fact,
    run_code_checks,
    run_inflation_checks,
    verified_skills_of,
)
from app.honesty.skills import find_skills, skill_keys

__all__ = [
    "JUDGE_SKIPPED_NOTE",
    "JUDGE_UNAVAILABLE_REASON",
    "RULES",
    "HonestyResult",
    "check_draft",
    "claimed_titles",
    "extract_claims",
    "extract_numbers",
    "fact_numbers",
    "find_skills",
    "is_usable_fact",
    "is_verbatim",
    "run_code_checks",
    "run_honesty",
    "run_inflation_checks",
    "skill_keys",
    "unsupported_numbers",
    "verified_skills_of",
]
