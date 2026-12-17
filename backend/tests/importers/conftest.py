"""Fixtures for the importer tests: the 3 fictional candidates and a fake AI provider.

No test here calls a real AI provider or the network.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.domain import AIUnavailable, ContactInfo

REPO_ROOT = Path(__file__).resolve().parents[3]
CANDIDATES_DIR = REPO_ROOT / "fixtures" / "candidates"
CANDIDATES = ["dev4y_rahul", "fresher_ananya", "gcc_manager_meera"]
EXTRACTED_KEYS = (
    "type",
    "text",
    "organization",
    "title",
    "start_date",
    "end_date",
    "metrics",
    "skills",
    "source_quote",
)
SOURCE_FILES = {
    "pdf": "inputs/old_resume.pdf",
    "docx": "inputs/old_resume.docx",
    "braindump": "inputs/braindump.txt",
}


def cdir(slug: str) -> Path:
    return CANDIDATES_DIR / slug


def ground_truth(slug: str) -> dict:
    return json.loads((cdir(slug) / "expected" / "ground_truth.json").read_text(encoding="utf-8"))


def gt_facts(slug: str, source_file: str) -> list[dict]:
    return [f for f in ground_truth(slug)["facts"] if f["source_file"] == source_file]


def as_extracted(fact: dict) -> dict:
    """An answer-key fact in the shape the AI returns (extracted_facts item)."""
    out = {k: fact[k] for k in EXTRACTED_KEYS}
    out["confidence"] = 0.9
    return out


def contact_values(slug: str) -> list[str]:
    """Every contact value of the candidate, in the spellings the inputs use."""
    c = ground_truth(slug)["contact"]
    digits = "".join(ch for ch in c["phone"] if ch.isdigit())[-10:]
    user_li = c["linkedin"].rstrip("/").rsplit("/", 1)[-1]
    user_gh = c["github"].rstrip("/").rsplit("/", 1)[-1]
    return [
        c["email"],
        c["phone"],
        digits,
        f"{digits[:5]} {digits[5:]}",
        c["name"],
        user_li,
        user_gh,
    ]


class FakeProvider:
    """Stands in for the AI provider: returns canned proposals and records what it was sent."""

    name = "fake"

    def __init__(self, proposals: list[dict] | None = None, *, unavailable: bool = False) -> None:
        self.proposals = proposals or []
        self.unavailable = unavailable
        self.calls: list[tuple[str, str]] = []

    def extract_facts(self, text: str, source_kind: str) -> list[dict]:
        self.calls.append((text, source_kind))
        if self.unavailable:
            raise AIUnavailable("AI_PROVIDER=none")
        return [dict(p) for p in self.proposals]


def github_client(slug: str, calls: list[str] | None = None) -> httpx.Client:
    """An httpx client whose transport serves the fixture's mocked GitHub JSON (no network)."""
    gh = cdir(slug) / "inputs" / "github"
    user = (gh / "user.json").read_bytes()
    repos = (gh / "repos.json").read_bytes()
    login = json.loads(user)["login"]

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        if request.url.path == f"/users/{login}":
            return httpx.Response(200, content=user, headers={"content-type": "application/json"})
        if request.url.path == f"/users/{login}/repos":
            return httpx.Response(200, content=repos, headers={"content-type": "application/json"})
        return httpx.Response(404, json={"message": "Not Found"})

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def no_network(monkeypatch):
    """Fail loudly if any code path opens a real HTTP connection."""

    def refuse(*args, **kwargs):
        raise AssertionError("network access in a test")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


def known_contact(slug: str) -> ContactInfo:
    c = ground_truth(slug)["contact"]
    return ContactInfo(
        name=c["name"],
        email=c["email"],
        phone=c["phone"],
        city=c["city"],
        links=(c["linkedin"], c["github"]),
    )
