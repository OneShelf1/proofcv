from __future__ import annotations

import uuid

import pytest

from app.ids import (
    from_fact_id,
    from_resume_id,
    from_suggestion_id,
    to_fact_id,
    to_resume_id,
    to_suggestion_id,
)


def test_resume_ids_round_trip():
    value = uuid.uuid4()
    public = to_resume_id(value)
    assert public == "res_" + value.hex
    assert len(public) == 4 + 32 and "-" not in public
    assert from_resume_id(public) == value


def test_suggestion_ids_round_trip():
    value = uuid.uuid4()
    assert to_suggestion_id(value) == "sug_" + value.hex
    assert from_suggestion_id(to_suggestion_id(value)) == value


def test_fact_ids_are_plain_uuid_strings():
    value = uuid.uuid4()
    assert to_fact_id(value) == str(value)
    assert from_fact_id(str(value)) == value


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "res_",
        "res_123",
        "sug_" + uuid.UUID(int=1).hex,  # wrong prefix
        "res_" + "ABCDEF" + uuid.UUID(int=1).hex[6:],  # upper case
        "res_" + str(uuid.UUID(int=1)),  # dashes
        "res_" + uuid.UUID(int=1).hex + "0",
        " res_" + uuid.UUID(int=1).hex,
        "res_8f2k1q9x",
        None,
        123,
    ],
)
def test_malformed_resume_ids_raise_value_error(bad):
    with pytest.raises(ValueError):
        from_resume_id(bad)


def test_malformed_suggestion_and_fact_ids_raise_value_error():
    with pytest.raises(ValueError):
        from_suggestion_id("res_" + uuid.uuid4().hex)
    with pytest.raises(ValueError):
        from_fact_id("not-a-uuid")
    with pytest.raises(ValueError):
        from_fact_id(uuid.uuid4().hex)  # no dashes: not the fact id form


def test_to_functions_reject_non_uuid():
    with pytest.raises(TypeError):
        to_resume_id("abc")  # type: ignore[arg-type]
