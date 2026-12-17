"""AI_PROVIDER=none: every call raises AIUnavailable, so callers take the no-AI path."""

from __future__ import annotations

from typing import Any, Self

from app.config import Settings
from app.domain import AIUnavailable

_MESSAGE = "AI is turned off (AI_PROVIDER=none)"


class NoneProvider:
    name = "none"

    def __init__(self, settings: Settings | None = None):
        self.settings = settings

    def bind(self, **_context: Any) -> Self:
        return self

    def extract_facts(self, text: str, source_kind: str, **_context: Any) -> list[dict[str, Any]]:
        raise AIUnavailable(_MESSAGE)

    def job_requirements(self, job_text: str, **_context: Any) -> dict[str, Any]:
        raise AIUnavailable(_MESSAGE)

    def tailor(
        self,
        facts: list[dict[str, Any]],
        job: dict[str, Any],
        audience: str,
        max_pages: int,
        **_context: Any,
    ) -> dict[str, Any]:
        raise AIUnavailable(_MESSAGE)

    def judge(self, items: list[dict[str, Any]], **_context: Any) -> dict[str, Any]:
        raise AIUnavailable(_MESSAGE)

    def interview_turn(self, state: dict[str, Any], **_context: Any) -> dict[str, Any]:
        raise AIUnavailable(_MESSAGE)
