"""Contract checks for openapi.yaml and contracts/schemas/*.schema.json.

Run from the repo root:

    uv run --no-project --with 'jsonschema[format-nongpl]' --with pyyaml \
        --with openapi-spec-validator python contracts/check_contracts.py

It is also a pytest module (``test_contracts``), so backend tests or CI can collect it.
Exits non-zero and prints every failure if any check fails.
"""

from __future__ import annotations

import copy
import json
import pathlib
import re
import sys
from typing import Any, Callable, Iterator

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

ROOT = pathlib.Path(__file__).resolve().parent.parent
OPENAPI = ROOT / "openapi.yaml"
SCHEMAS = ROOT / "contracts" / "schemas"
AI_SCHEMAS = {"extracted_facts", "job_requirements", "tailor_output", "judge_output", "interview_turn"}
OPENAPI_URI = "urn:proofcv:openapi"
FORMATS = FormatChecker()

Errors = list[str]


# --------------------------------------------------------------------------- helpers
def walk(node: Any, path: str = "#") -> Iterator[tuple[str, Any]]:
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}/{i}")


def load_openapi() -> dict:
    return yaml.safe_load(OPENAPI.read_text())


def load_schemas() -> dict[str, dict]:
    return {f.name.removesuffix(".schema.json"): json.loads(f.read_text())
            for f in sorted(SCHEMAS.glob("*.schema.json"))}


def openapi_validator(spec: dict, schema_name: str) -> Draft202012Validator:
    registry = Registry().with_resource(OPENAPI_URI, Resource(contents=spec, specification=DRAFT202012))
    return Draft202012Validator({"$ref": f"{OPENAPI_URI}#/components/schemas/{schema_name}"},
                                registry=registry, format_checker=FORMATS)


def openapi_schema_validator(spec: dict, schema: dict) -> Draft202012Validator:
    registry = Registry().with_resource(OPENAPI_URI, Resource(contents=spec, specification=DRAFT202012))
    schema = copy.deepcopy(schema)
    for _, node in walk(schema):
        if isinstance(node, dict) and isinstance(node.get("$ref"), str) and node["$ref"].startswith("#/"):
            node["$ref"] = OPENAPI_URI + node["$ref"]
    return Draft202012Validator(schema, registry=registry, format_checker=FORMATS)


def deref(spec: dict, node: Any) -> Any:
    while isinstance(node, dict) and "$ref" in node and len(node) == 1:
        target: Any = spec
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


def errs(v: Draft202012Validator, instance: Any) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in v.iter_errors(instance)]


# --------------------------------------------------------------------------- checks
def check_openapi_spec() -> Errors:
    from openapi_spec_validator import validate
    try:
        validate(load_openapi())
    except Exception as exc:  # noqa: BLE001 - report any validator failure
        return [f"openapi.yaml: {exc}"]
    return []


def check_json_schema_files() -> Errors:
    out: Errors = []
    for name, schema in load_schemas().items():
        try:
            Draft202012Validator.check_schema(schema)
        except Exception as exc:  # noqa: BLE001
            out.append(f"{name}: not a valid Draft 2020-12 schema: {exc}")
            continue
        if not schema.get("examples"):
            out.append(f"{name}: no examples")
        v = Draft202012Validator(schema, format_checker=FORMATS)
        for i, ex in enumerate(schema.get("examples", [])):
            out += [f"{name} example {i}: {e}" for e in errs(v, ex)]
        for path, node in walk(schema):
            if isinstance(node, dict) and node.get("type") == "object" and node.get("additionalProperties") is not False:
                out.append(f"{name} {path}: object without additionalProperties: false")
    return out


def check_ai_schema_subset() -> Errors:
    """The five AI schemas must stay inside the structured-outputs subset."""
    out: Errors = []
    banned = {"if", "then", "else", "not", "oneOf", "patternProperties", "dependentRequired",
              "dependentSchemas", "unevaluatedProperties", "prefixItems", "contains"}
    for name, schema in load_schemas().items():
        if name not in AI_SCHEMAS:
            continue
        for path, node in walk(schema):
            if not isinstance(node, dict) or "/examples" in path:
                continue
            for key in banned & node.keys():
                out.append(f"{name} {path}: unsupported keyword {key!r}")
            if "format" in node and node["format"] not in {"date-time", "date"}:
                out.append(f"{name} {path}: format {node['format']!r}")
            if "pattern" in node and re.search(r"\(\?[=!<]", node["pattern"]):
                out.append(f"{name} {path}: lookaround in pattern")
            if node.get("minItems", 0) not in (0, 1):
                out.append(f"{name} {path}: minItems {node['minItems']}")
    return out


def _media_examples(spec: dict) -> Iterator[tuple[str, dict, Any]]:
    for p, item in spec["paths"].items():
        for method, op in item.items():
            if method == "parameters":
                continue
            bodies = []
            if "requestBody" in op:
                bodies.append(("request", op["requestBody"]))
            for code, resp in op.get("responses", {}).items():
                bodies.append((code, deref(spec, resp)))
            for label, body in bodies:
                for mtype, media in body.get("content", {}).items():
                    if "schema" not in media or mtype != "application/json":
                        continue
                    where = f"{method.upper()} {p} {label}"
                    if "example" in media:
                        yield where, media["schema"], media["example"]
                    for ex_name, ex in media.get("examples", {}).items():
                        yield f"{where} [{ex_name}]", media["schema"], deref(spec, ex)["value"]


def check_openapi_examples() -> Errors:
    spec = load_openapi()
    out: Errors = []
    count = 0
    for where, schema, value in _media_examples(spec):
        count += 1
        out += [f"{where}: {e}" for e in errs(openapi_schema_validator(spec, schema), value)]
    for name, schema in spec["components"]["schemas"].items():
        for i, ex in enumerate(schema.get("examples", [])):
            count += 1
            out += [f"components.schemas.{name} example {i}: {e}" for e in errs(openapi_validator(spec, name), ex)]
    if count < 20:
        out.append(f"only {count} OpenAPI examples found; expected at least 20")
    return out


def check_openapi_coverage() -> Errors:
    spec = load_openapi()
    out: Errors = []
    for p, item in spec["paths"].items():
        for method, op in item.items():
            if method == "parameters":
                continue
            where = f"{method.upper()} {p}"
            codes = set(op["responses"])
            need = {"401", "429", "500"} | ({"403"} if op.get("x-required-scopes") else set())
            for c in sorted(need - codes):
                out.append(f"{where}: missing response {c}")
            if "x-required-scopes" not in op:
                out.append(f"{where}: no x-required-scopes")
            elif op["security"][0]["bearerAuth"] != op["x-required-scopes"]:
                out.append(f"{where}: security scopes differ from x-required-scopes")
            if "429" in codes and "Retry-After" not in deref(spec, op["responses"]["429"]).get("headers", {}):
                out.append(f"{where}: 429 without Retry-After")
            if "401" in codes and "WWW-Authenticate" not in deref(spec, op["responses"]["401"]).get("headers", {}):
                out.append(f"{where}: 401 without WWW-Authenticate")
            etag = deref(spec, op["responses"].get("200", {})).get("headers", {}).get("ETag")
            if etag:
                params = [deref(spec, x).get("name") for x in op.get("parameters", [])]
                if "If-None-Match" not in params or "304" not in codes:
                    out.append(f"{where}: sends ETag but lacks If-None-Match / 304")
    headers = spec["components"]["headers"]
    if headers["ResumeETag"]["example"] == headers["ResumePdfETag"]["example"]:
        out.append("resume JSON and PDF ETag examples must differ")
    return out


def check_field_parity() -> Errors:
    """OpenAPI component schemas that mirror a JSON Schema file must have the same fields."""
    spec = load_openapi()
    files = load_schemas()
    comps = spec["components"]["schemas"]
    pairs = [
        (comps["HonestyReport"], files["honesty_report"], "HonestyReport"),
        (comps["DroppedBullet"], files["honesty_report"]["$defs"]["DroppedBullet"], "DroppedBullet"),
        (comps["CodeCheck"], files["honesty_report"]["$defs"]["CodeCheck"], "CodeCheck"),
        (comps["JudgeVerdict"], files["honesty_report"]["$defs"]["Verdict"], "JudgeVerdict"),
        (comps["JudgeVerdict"], files["judge_output"]["$defs"]["Verdict"], "JudgeVerdict/judge_output"),
        (comps["Bullet"], files["tailor_output"]["$defs"]["Line"], "Bullet"),
        (comps["Section"], files["tailor_output"]["$defs"]["Section"], "Section"),
        (comps["KeywordCoverage"], files["tailor_output"]["$defs"]["KeywordCoverage"], "KeywordCoverage"),
        (comps["Gap"], files["tailor_output"]["$defs"]["Gap"], "Gap"),
    ]
    out: Errors = []
    for a, b, label in pairs:
        if set(a["properties"]) != set(b["properties"]):
            out.append(f"{label}: fields differ {sorted(a['properties'])} vs {sorted(b['properties'])}")
        if set(a.get("required", [])) != set(b.get("required", [])):
            out.append(f"{label}: required differs")
    if comps["CodeCheck"]["properties"]["rule"]["enum"] != files["honesty_report"]["$defs"]["CodeCheck"]["properties"]["rule"]["enum"]:
        out.append("CodeCheck.rule enum differs")
    return out


def _case(label: str, validator: Draft202012Validator, instance: Any, ok: bool) -> Errors:
    found = errs(validator, instance)
    if ok and found:
        return [f"negative test {label!r} should pass: {found}"]
    if not ok and not found:
        return [f"negative test {label!r} should fail but validated"]
    return []


def check_rules() -> Errors:
    """Targeted pass/fail cases for rules the review found unenforced."""
    spec = load_openapi()
    files = load_schemas()
    V: Callable[[str], Draft202012Validator] = lambda n: openapi_validator(spec, n)  # noqa: E731
    resume = deref(spec, spec["components"]["examples"]["ResumeKestrel"])["value"]
    profile = deref(spec, spec["components"]["examples"]["ProfileNoContact"])["value"]
    tailor = Draft202012Validator(files["tailor_output"], format_checker=FORMATS)
    honesty = Draft202012Validator(files["honesty_report"], format_checker=FORMATS)
    out: Errors = []
    out += _case("resume summary null", V("Resume"), {**resume, "summary": None}, True)
    out += _case("resume summary without fact_ids", V("Resume"), {**resume, "summary": {"text": "x", "fact_ids": []}}, False)
    out += _case("bullet without fact_ids", V("Bullet"), {"text": "x", "fact_ids": []}, False)
    out += _case("tailor summary null", tailor, {**files["tailor_output"]["examples"][0], "summary": None}, True)
    out += _case("insufficient_scope without required", V("Error"), {"error": "insufficient_scope"}, False)
    out += _case("insufficient_scope with required", V("Error"), {"error": "insufficient_scope", "required": "answers:read"}, True)
    out += _case("required on another error", V("Error"), {"error": "not_found", "required": "x"}, False)
    out += _case("honesty_check_failed without report", V("Error"), {"error": "honesty_check_failed"}, False)
    out += _case("validation_error without fields", V("Error"), {"error": "validation_error"}, False)
    out += _case("rate_limited without retry_after", V("Error"), {"error": "rate_limited"}, False)
    out += _case("framework default 422 body", V("Error"), {"detail": [{"loc": ["body"], "msg": "x"}]}, False)
    out += _case("timestamp with offset", V("Timestamp"), "2026-12-17T15:11:12+05:30", False)
    out += _case("timestamp UTC", V("Timestamp"), "2026-12-17T09:41:12Z", True)
    out += _case("honesty checked_at offset", honesty, {**files["honesty_report"]["examples"][0], "checked_at": "2026-12-17T15:11:12+05:30"}, False)
    out += _case("meta profile_version 0", V("Meta"), {"profile_version": 0, "updated_at": "2026-12-17T09:41:12Z", "api_version": "v1"}, True)
    out += _case("profile without contact", V("Profile"), profile, True)
    out += _case("profile contact null", V("Profile"), {**profile, "contact": None}, False)
    out += _case("profile contact empty", V("Profile"), {**profile, "contact": {}}, False)
    out += _case("profile without bullets", V("Profile"), {k: v for k, v in profile.items() if k != "bullets"}, False)
    out += _case("dropped bullet without index", V("DroppedBullet"), {"text": "x", "fact_ids": [], "reason": "y"}, False)
    out += _case("suggestion request with key_name", V("SuggestionCreateRequest"),
                 {"fact": {"type": "bullet", "text": "x"}, "reason": "y", "from_app": "a", "key_name": "spoof"}, False)
    return out


def check_fictional_contacts() -> Errors:
    """Example contact data must be obviously fictional."""
    out: Errors = []
    text = OPENAPI.read_text() + "".join(f.read_text() for f in SCHEMAS.glob("*.json"))
    for m in re.finditer(r"\+91[\s-]?[6-9]\d{9}", text):
        out.append(f"dialable Indian mobile number in examples: {m.group(0)}")
    for m in re.finditer(r"https?://(?:www\.)?(linkedin\.com|github\.com)/\S+", text):
        out.append(f"real-domain profile URL in examples: {m.group(0)}")
    return out


CHECKS = [check_openapi_spec, check_json_schema_files, check_ai_schema_subset, check_openapi_examples,
          check_openapi_coverage, check_field_parity, check_rules, check_fictional_contacts]


def run() -> Errors:
    failures: Errors = []
    for check in CHECKS:
        found = check()
        print(f"{'ok  ' if not found else 'FAIL'} {check.__name__}")
        failures += [f"{check.__name__}: {f}" for f in found]
    return failures


def test_contracts() -> None:
    failures = run()
    assert not failures, "\n".join(failures)


if __name__ == "__main__":
    problems = run()
    for p in problems:
        print("  -", p)
    sys.exit(1 if problems else 0)
