"""Shared helpers for the AI-layer tests. No real API is ever called."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import REPO_ROOT, Settings
from app.domain import ContactInfo

FIXTURES = REPO_ROOT / "fixtures" / "candidates"
CANDIDATES = sorted(p.name for p in FIXTURES.iterdir() if (p / "expected").is_dir())


def ground_truth(slug: str) -> dict[str, Any]:
    return json.loads((FIXTURES / slug / "expected" / "ground_truth.json").read_text())


def fixture_contact(slug: str) -> ContactInfo:
    raw = ground_truth(slug)["contact"]
    links = tuple(raw[k] for k in ("linkedin", "github", "portfolio") if raw.get(k))
    return ContactInfo(
        name=raw.get("name"),
        email=raw.get("email"),
        phone=raw.get("phone"),
        city=raw.get("city"),
        links=links,
    )


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "ai_provider": "claude",
        "anthropic_api_key": "test-key-not-real",
        "ollama_base_url": "http://ollama.test:11434",
        "ollama_model": "llama-test",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def claude_response(
    payload: Any,
    *,
    model: str = "claude-haiku-5-5",
    stop_reason: str = "end_turn",
    input_tokens: int = 120,
    output_tokens: int = 40,
    cache_read: int = 0,
) -> SimpleNamespace:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(
        model=model,
        stop_reason=stop_reason,
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        usage=SimpleNamespace(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=cache_read,
        ),
    )


class _Endpoint:
    def __init__(self, owner: FakeAnthropic, label: str):
        self._owner = owner
        self._label = label

    def create(self, **kwargs: Any) -> Any:
        self._owner.calls.append((self._label, kwargs))
        if not self._owner.responses:
            raise AssertionError("FakeAnthropic: no response queued")
        item = self._owner.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeAnthropic:
    """Stands in for ``anthropic.Anthropic``: records every request, replays queued responses."""

    def __init__(self, *responses: Any, **client_kwargs: Any):
        self.client_kwargs = client_kwargs
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.messages = _Endpoint(self, "messages")
        self.beta = SimpleNamespace(messages=_Endpoint(self, "beta.messages"))

    def queue(self, *responses: Any) -> FakeAnthropic:
        self.responses.extend(responses)
        return self


class FakeSession:
    """Collects rows passed to ``add`` (record_ai_request only adds; the caller commits)."""

    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, row: Any) -> None:
        self.added.append(row)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def fake_session() -> FakeSession:
    return FakeSession()


def outgoing_text(request: dict[str, Any]) -> str:
    """All text a request would send, minus the output schema (which is static contract text)."""
    trimmed = {k: v for k, v in request.items() if k not in {"output_config", "format"}}
    return json.dumps(trimmed, ensure_ascii=False)


__all__ = [
    "CANDIDATES",
    "FakeAnthropic",
    "FakeSession",
    "claude_response",
    "fixture_contact",
    "ground_truth",
    "make_settings",
    "outgoing_text",
]
