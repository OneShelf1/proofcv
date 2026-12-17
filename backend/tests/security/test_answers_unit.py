"""validate_answers and the padding of stored answers, without a database."""

import pytest

from app.security import answers
from app.security.crypto import decrypt_str, encrypt_str


@pytest.mark.parametrize(
    "bad",
    [
        {"notice_period_days": 181},
        {"notice_period_days": -1},
        {"notice_period_days": "60"},
        {"notice_period_days": True},
        {"notice_period_days": 60.0},
        {"current_ctc_lpa": -1},
        {"current_ctc_lpa": 10**400},
        {"current_ctc_lpa": 1e9},
        {"current_ctc_lpa": "12"},
        {"expected_ctc_lpa": float("nan")},
        {"expected_ctc_lpa": float("inf")},
        {"preferred_cities": "Pune"},
        {"preferred_cities": {"Pune": 1}},
        {"preferred_cities": 5},
        {"preferred_cities": ["Pune", 5]},
        {"preferred_cities": ["P" * (answers.MAX_CITY_LENGTH + 1)]},
        {"preferred_cities": ["Pune\nMumbai"]},
        {"preferred_cities": [f"City {i}" for i in range(answers.MAX_CITIES + 1)]},
        {"relocation": "yes"},
        {"work_authorization": "citizen"},
        {"work_authorization": ["indian_citizen"]},
        {"date_of_birth": "2000-01-01"},
    ],
)
def test_bad_answers_raise_value_error(bad):
    with pytest.raises(ValueError):
        answers.validate_answers(bad)


def test_non_mapping_raises_value_error():
    with pytest.raises(ValueError):
        answers.validate_answers(["notice_period_days"])


def test_valid_answers_are_normalised():
    clean = answers.validate_answers(
        {
            "notice_period_days": 0,
            "current_ctc_lpa": 12,
            "preferred_cities": (" Pune ", "Bengaluru", "Pune", ""),
            "work_authorization": "other",
        }
    )
    assert clean == {
        "notice_period_days": 0,
        "current_ctc_lpa": 12.0,
        "expected_ctc_lpa": None,
        "preferred_cities": ["Pune", "Bengaluru"],
        "relocation": None,
        "work_authorization": "other",
    }
    assert answers.validate_answers({"preferred_cities": None})["preferred_cities"] == []


def _ciphertext_lengths(mapping):
    clean = answers.validate_answers(mapping)
    return {key: len(encrypt_str(answers._pad(key, clean[key]))) for key in answers.FIELDS}


def test_ciphertext_length_does_not_reveal_the_answers():
    empty = _ciphertext_lengths({})
    full = _ciphertext_lengths(
        {
            "notice_period_days": 180,
            "current_ctc_lpa": 99999.99999999999,
            "expected_ctc_lpa": 0.5,
            "preferred_cities": ["\U0001f3d9" * answers.MAX_CITY_LENGTH] * 1
            + [f"{'न' * (answers.MAX_CITY_LENGTH - 2)}{i:02d}" for i in range(9)],
            "relocation": False,
            "work_authorization": "requires_sponsorship",
        }
    )
    other = _ciphertext_lengths({"work_authorization": "other", "preferred_cities": ["Pune"]})
    assert empty == full == other


def test_padded_values_round_trip():
    import json

    for key, value in [("preferred_cities", ["Pune", "Kochi"]), ("current_ctc_lpa", 14.5)]:
        token = encrypt_str(answers._pad(key, value))
        assert json.loads(decrypt_str(token)) == value
