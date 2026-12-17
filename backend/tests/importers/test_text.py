"""Number, skill and wording checks used on every proposed fact."""

from __future__ import annotations

import pytest

from app.importers.support import date_supported, skill_supported, title_supported
from app.importers.text import metric_supported, split_sentences, unsupported_numbers


@pytest.mark.parametrize(
    "text,quote,bad",
    [
        ("served 10k users", "for 10 users", [10000]),
        ("served 10 million users", "for 10 users", [10000000]),
        ("led a team of ten engineers", "team of 4", [10]),
        ("since 2015", "since 2016", [2015]),
        ("CGPA 9.6", "CGPA 7.6", [9.6]),
        ("30% faster", "30 ms faster", [30]),
        ("team of 4", "team of four", []),
        ("5,000 requests a day", "around 5k requests per day", []),
        ("batch 2022-2026", "batch 2022-26", []),
        ("3x faster", "3x faster builds", []),
        ("FY24 revenue grew", "revenue grew", []),
        ("joined in Jul 2018", "Jul'18 - Apr'21", []),
        ("from 07/2021", "07/2021 - Till Date", []),
    ],
)
def test_unsupported_numbers(text, quote, bad):
    assert unsupported_numbers(text, quote) == [float(b) for b in bad]


@pytest.mark.parametrize(
    "value,unit,quote,ok",
    [
        (10, "thousand users", "for 10 users", False),
        (5, "k requests", "5k requests", True),
        (5000, "requests", "5k requests", True),
        (30, "%", "30 ms", False),
        (30, "%", "by 30%", True),
        (8.4, "CGPA", "CGPA 8.4", True),
        (2.4, "crore", "INR 2.4 crore per year", True),
    ],
)
def test_metric_supported(value, unit, quote, ok):
    assert metric_supported(value, unit, quote) is ok


@pytest.mark.parametrize(
    "skill,text,ok",
    [
        ("Spring Boot", "built with spring-boot", True),
        ("MongoDB", "Mongo DB", True),
        ("Kubernetes", "only touched k8s once", True),
        ("Hibernate", "Hibernet", True),
        ("Express.js", "Node.js and Express", True),
        ("Java", "JavaScript and TypeScript", False),
        ("Kubernetes", "Java", False),
        ("Kafka", "reduced latency", False),
    ],
)
def test_skill_supported(skill, text, ok):
    assert skill_supported(skill, text) is ok


def test_title_rank_words_must_be_in_the_source():
    assert title_supported("Software Engineer", "Software Engineer (Associate till Jun 2022)")
    assert not title_supported("Senior Software Engineer", "Software Engineer at Kestrel")
    assert not title_supported("Engineering Manager", "Software Engineer at Kestrel")
    assert title_supported("Technical Lead", "became TL in Apr 2017")


def test_dates_need_the_year_and_month_together():
    assert date_supported("2021-07", "Kestrel Payments, Pune Jul 2021 - Present")
    assert date_supported("2025-05", "(15/05/2025 - 14/07/2025)")
    assert date_supported("2018-07", "Bangalore Jul'18 - Apr'21")
    assert not date_supported("2021-08", "Kestrel Payments 2021 - 2023")
    assert not date_supported("2015-01", "Software Engineer at Kestrel")


def test_short_fragments_stay_with_the_sentence_before():
    cell = "Toy double-entry ledger in Spring Boot. Weekend project. Used it to learn JPA."
    assert split_sentences(cell) == [
        "Toy double-entry ledger in Spring Boot. Weekend project.",
        "Used it to learn JPA.",
    ]
