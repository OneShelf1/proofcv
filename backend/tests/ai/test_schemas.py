import copy
import json

import pytest

from app.ai.schemas import (
    AI_SCHEMAS,
    SchemaValidationError,
    load_schema,
    schema_errors,
    schema_for_output,
    schemas_dir,
    strip_for_output,
    validate,
)

ALL_SCHEMAS = sorted(p.name.removesuffix(".schema.json") for p in schemas_dir().glob("*.json"))
UNSUPPORTED = {
    "$schema",
    "$id",
    "title",
    "examples",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
}


def _keys(node, acc, parent=None):
    if isinstance(node, dict):
        for key, value in node.items():
            if parent not in {"properties", "$defs"}:
                acc.add(key)
            _keys(value, acc, key)
    elif isinstance(node, list):
        for item in node:
            _keys(item, acc, parent)
    return acc


def test_every_contract_schema_is_found():
    assert set(AI_SCHEMAS) <= set(ALL_SCHEMAS)
    assert "job" in ALL_SCHEMAS


@pytest.mark.parametrize("name", ALL_SCHEMAS)
def test_contract_examples_validate(name):
    schema = load_schema(name)
    assert schema["examples"], name
    for example in schema["examples"]:
        assert schema_errors(name, example) == [], name


@pytest.mark.parametrize("name", AI_SCHEMAS)
def test_output_schema_drops_unsupported_keywords(name):
    sent = schema_for_output(name)
    keywords = _keys(sent, set())
    assert not keywords & UNSUPPORTED, keywords & UNSUPPORTED
    assert sent["additionalProperties"] is False
    # Stable text: the schema is part of the cached request, so it must not vary.
    assert json.dumps(sent, sort_keys=True) == json.dumps(schema_for_output(name), sort_keys=True)


def test_strip_keeps_properties_named_like_keywords():
    sent = schema_for_output("extracted_facts")
    fact = sent["$defs"]["ExtractedFact"]
    assert "title" in fact["properties"]  # a property called "title" is not metadata
    assert "minLength" not in fact["properties"]["source_quote"]
    assert "minimum" not in fact["properties"]["confidence"]
    assert fact["properties"]["start_date"] == {"$ref": "#/$defs/YearMonth"}
    # The full schema on disk still has the limits (they are validated in code).
    full = load_schema("extracted_facts")["$defs"]["ExtractedFact"]["properties"]
    assert full["source_quote"]["minLength"] == 1
    assert full["confidence"]["maximum"] == 1


def test_strip_keeps_min_items_zero_or_one_only():
    stripped = strip_for_output({"type": "array", "minItems": 3, "items": {"minItems": 1}})
    assert stripped == {"type": "array", "items": {"minItems": 1}}
    assert schema_for_output("tailor_output")["$defs"]["FactIds"]["minItems"] == 1


def _fact(**changes):
    fact = copy.deepcopy(load_schema("extracted_facts")["examples"][0]["facts"][1])
    fact.update(changes)
    return {"facts": [fact]}


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        (_fact(source_quote=""), "shorter than 1"),
        (_fact(confidence=1.5), "above maximum"),
        (_fact(confidence=-0.1), "below minimum"),
        (_fact(start_date="2022-13"), "matches none of anyOf"),
        (_fact(type="link"), "not one of"),
        (_fact(surprise=True), "unexpected property"),
        (_fact(metrics=[{"value": "48", "unit": "hours"}]), "expected number"),
        ({"facts": [{"type": "skill"}]}, "missing required"),
        ({}, "missing required 'facts'"),
    ],
)
def test_full_schema_rules_are_enforced(value, fragment):
    errors = schema_errors("extracted_facts", value)
    assert any(fragment in error for error in errors), errors


def test_tailor_lines_need_a_fact_id_and_judge_index_minimum():
    draft = copy.deepcopy(load_schema("tailor_output")["examples"][0])
    draft["sections"][0]["bullets"][0]["fact_ids"] = []
    assert any("fewer than 1" in e for e in schema_errors("tailor_output", draft))

    verdicts = {
        "verdicts": [{"bullet_index": -2, "supported": True, "issue": "none", "explanation": "x"}]
    }
    assert any("below minimum" in e for e in schema_errors("judge_output", verdicts))
    verdicts["verdicts"][0]["bullet_index"] = True  # a bool is not an integer
    assert schema_errors("judge_output", verdicts)


def test_validate_raises_with_paths():
    with pytest.raises(SchemaValidationError) as caught:
        validate("job_requirements", {"must_have": [], "nice_to_have": [], "seniority": "guru"})
    assert caught.value.schema_name == "job_requirements"
    assert any(e.startswith("$.seniority") for e in caught.value.errors)
    assert any("audience_hint" in e for e in caught.value.errors)


def test_date_time_format_is_checked():
    report = copy.deepcopy(load_schema("honesty_report")["examples"][0])
    report["checked_at"] = "yesterday"
    assert schema_errors("honesty_report", report)
