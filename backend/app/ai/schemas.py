"""Contract schemas for AI calls: load, strip for sending, validate in full.

The JSON files in ``contracts/schemas/`` are the source of truth. Structured outputs accept
only a subset of JSON Schema, so :func:`schema_for_output` removes the keywords they do not
support before a schema is sent. Every response is then validated against the **full** file
by :func:`validate`, a small Draft 2020-12 validator for the keywords the contracts use
(``jsonschema`` is not a dependency).
"""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import REPO_ROOT

AI_SCHEMAS = (
    "extracted_facts",
    "job_requirements",
    "tailor_output",
    "judge_output",
    "interview_turn",
)

# Keywords structured outputs do not support (numeric and string-length limits) plus
# metadata that only adds noise to the request. minItems is supported only as 0 or 1.
_STRIP_KEYS = frozenset(
    {
        "$schema",
        "$id",
        "title",
        "examples",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "maxItems",
        "uniqueItems",
        "minContains",
        "maxContains",
    }
)
# Containers whose keys are names, not keywords: never strip a property called "title".
_NAME_MAPS = frozenset({"properties", "$defs", "definitions"})


class SchemaValidationError(ValueError):
    """Output does not match a contract schema. ``errors`` lists ``path: problem`` strings."""

    def __init__(self, schema_name: str, errors: list[str]):
        self.schema_name = schema_name
        self.errors = errors
        shown = "; ".join(errors[:5])
        more = f" (+{len(errors) - 5} more)" if len(errors) > 5 else ""
        super().__init__(f"{schema_name}: {shown}{more}")


def schemas_dir() -> Path:
    """``contracts/schemas`` at the repo root; ``PROOFCV_CONTRACTS_DIR`` overrides it."""
    override = os.environ.get("PROOFCV_CONTRACTS_DIR")
    if override:
        return Path(override)
    return REPO_ROOT / "contracts" / "schemas"


@lru_cache
def _load(name: str) -> str:
    path = schemas_dir() / f"{name}.schema.json"
    return path.read_text(encoding="utf-8")


def load_schema(name: str) -> dict[str, Any]:
    """The full contract schema ``contracts/schemas/<name>.schema.json`` (a fresh copy)."""
    return json.loads(_load(name))


def strip_for_output(schema: Any) -> Any:
    """Return a copy of ``schema`` without keywords structured outputs do not support."""
    if isinstance(schema, list):
        return [strip_for_output(item) for item in schema]
    if not isinstance(schema, dict):
        return copy.deepcopy(schema)
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _STRIP_KEYS:
            continue
        if key == "minItems" and isinstance(value, int) and value > 1:
            continue
        if key in _NAME_MAPS and isinstance(value, dict):
            out[key] = {name: strip_for_output(sub) for name, sub in value.items()}
        else:
            out[key] = strip_for_output(value)
    return out


@lru_cache
def _output_schema_text(name: str) -> str:
    return json.dumps(strip_for_output(load_schema(name)), sort_keys=True)


def schema_for_output(name: str) -> dict[str, Any]:
    """The schema to send as ``output_config.format.schema`` (stripped, stable key order)."""
    return json.loads(_output_schema_text(name))


# --------------------------------------------------------------------------------------------
# Validator
# --------------------------------------------------------------------------------------------

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: (
        (isinstance(v, int) and not isinstance(v, bool))
        or (isinstance(v, float) and v.is_integer())
    ),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}

_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")


def _format_ok(fmt: str, value: str) -> bool:
    try:
        if fmt == "date-time":
            if not _DATE_TIME.match(value):
                return False
            datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
        elif fmt == "date":
            date.fromisoformat(value)
            return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
    except ValueError:
        return False
    return True  # unknown formats are annotations only


def _resolve(root: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref!r}")
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def _check(value: Any, schema: Any, root: dict[str, Any], path: str, errors: list[str]) -> None:
    if schema is True or schema == {}:
        return
    if schema is False:
        errors.append(f"{path}: not allowed")
        return

    if "$ref" in schema:
        _check(value, _resolve(root, schema["$ref"]), root, path, errors)

    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPE_CHECKS[t](value) for t in types):
            errors.append(f"{path}: expected {'/'.join(types)}, got {type(value).__name__}")
            return

    if "const" in schema and not _equal(value, schema["const"]):
        errors.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and not any(_equal(value, option) for option in schema["enum"]):
        # The offending value is not echoed: errors can reach logs and exception messages.
        errors.append(f"{path}: value not one of {schema['enum']}")

    if "anyOf" in schema and not any(
        _errors_for(value, sub, root, path) == [] for sub in schema["anyOf"]
    ):
        errors.append(f"{path}: matches none of anyOf")
    if "oneOf" in schema:
        matches = sum(_errors_for(value, sub, root, path) == [] for sub in schema["oneOf"])
        if matches != 1:
            errors.append(f"{path}: must match exactly one of oneOf (matched {matches})")
    for sub in schema.get("allOf", []):
        _check(value, sub, root, path, errors)

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match pattern")
        if "format" in schema and not _format_ok(schema["format"], value):
            errors.append(f"{path}: not a valid {schema['format']}")

    if isinstance(value, int | float) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: not above {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            errors.append(f"{path}: not below {schema['exclusiveMaximum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for index, item in enumerate(value):
                _check(item, schema["items"], root, f"{path}[{index}]", errors)
        if schema.get("uniqueItems"):
            seen = [json.dumps(item, sort_keys=True) for item in value]
            if len(seen) != len(set(seen)):
                errors.append(f"{path}: items are not unique")

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required {key!r}")
        for key, item in value.items():
            if key in properties:
                _check(item, properties[key], root, f"{path}.{key}", errors)
            elif "additionalProperties" in schema:
                extra = schema["additionalProperties"]
                if extra is False:
                    errors.append(f"{path}: unexpected property {key!r}")
                elif isinstance(extra, dict):
                    _check(item, extra, root, f"{path}.{key}", errors)


def _errors_for(value: Any, schema: Any, root: dict[str, Any], path: str) -> list[str]:
    errors: list[str] = []
    _check(value, schema, root, path, errors)
    return errors


def schema_errors(name: str, value: Any) -> list[str]:
    """Every way ``value`` breaks the full contract schema ``name`` (empty list = valid)."""
    root = load_schema(name)
    return _errors_for(value, root, root, "$")


def validate(name: str, value: Any) -> Any:
    """Return ``value`` if it matches the full schema ``name``; else raise SchemaValidationError."""
    errors = schema_errors(name, value)
    if errors:
        raise SchemaValidationError(name, errors)
    return value
