"""Contract checks from openapi.yaml: bodies validated with jsonschema, headers checked."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from tests.web.helpers import REPO_ROOT

SPEC_FILE = REPO_ROOT / "openapi.yaml"
URI = "urn:proofcv:openapi"
PREFIX = "/api/v1"


@lru_cache
def spec() -> dict[str, Any]:
    return yaml.safe_load(SPEC_FILE.read_text("utf-8"))


@lru_cache
def _registry() -> Registry:
    return Registry().with_resource(URI, Resource(contents=spec(), specification=DRAFT202012))


def _resolve(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        parts = node["$ref"].lstrip("#/").split("/")
        node = spec()
        for part in parts:
            node = node[part]
    return node


def operations() -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method, path, op)
        for path, item in spec()["paths"].items()
        for method, op in item.items()
        if method in {"get", "post"}
    ]


def documented(method: str, path: str) -> dict[str, Any]:
    return spec()["paths"][path][method]["responses"]


def validate(body: Any, schema: dict[str, Any]) -> None:
    v = Draft202012Validator(
        _with_refs(schema),
        registry=_registry(),
        format_checker=FormatChecker(),
    )
    errors = sorted(v.iter_errors(body), key=lambda e: list(e.path))
    assert not errors, "; ".join(f"{list(e.path)}: {e.message[:200]}" for e in errors[:5])


def _with_refs(schema: Any) -> Any:
    """Rewrite local '#/...' refs to the registered spec URI."""
    if isinstance(schema, dict):
        return {
            k: (f"{URI}{v}" if k == "$ref" and v.startswith("#") else _with_refs(v))
            for k, v in schema.items()
        }
    if isinstance(schema, list):
        return [_with_refs(v) for v in schema]
    return schema


def schema(name: str) -> dict[str, Any]:
    return {"$ref": f"#/components/schemas/{name}"}


def check(response, method: str, path: str, covered: set | None = None) -> Any:
    """Assert ``response`` matches the documented response for its status; return the body."""
    status = str(response.status_code)
    responses = documented(method, path)
    assert status in responses, (
        f"{method.upper()} {path}: undocumented {status}: {response.text[:300]}"
    )
    doc = _resolve(responses[status])
    for name, header in (doc.get("headers") or {}).items():
        header = _resolve(header)
        value = response.headers.get(name)
        assert value is not None, f"{method} {path} {status}: missing header {name}"
        hs = header.get("schema", {})
        if "pattern" in hs:
            assert re.search(hs["pattern"], value), (name, value)
        if name == "Vary":  # the contract: a list that includes Authorization (maybe Origin)
            assert "Authorization" in [v.strip() for v in value.split(",")], value
        elif "const" in hs:
            assert value == hs["const"], (name, value)
        if "enum" in hs:
            assert value in hs["enum"], (name, value)
        if hs.get("type") == "integer":
            assert int(value) >= hs.get("minimum", 0), (name, value)
    body = None
    content = doc.get("content") or {}
    if "application/json" in content:
        body = response.json()
        validate(body, content["application/json"]["schema"])
    elif "application/pdf" in content:
        assert response.headers["content-type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")
    else:
        assert response.content == b"", f"{status} should have no body"
    if covered is not None:
        covered.add((method, path, status))
    return body
