"""Small domain types shared by every backend module.

Fact dicts everywhere use the keys of ``contracts/schemas/extracted_facts.schema.json`` items
(type, text, organization, title, start_date, end_date, metrics, skills, source_quote,
confidence) plus ``id`` (str), ``status`` (unverified | verified | rejected), ``visibility``
(resume | private) and ``evidence`` (str | None).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ContactInfo:
    """A candidate's contact details. Stored encrypted; never sent to an AI provider."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None
    city: str | None = None
    links: tuple[str, ...] = ()


class AIUnavailable(Exception):  # noqa: N818 - name fixed by the shared interface
    """No AI is available: AI_PROVIDER=none, or the provider is unreachable or failing.

    Callers fall back to the no-AI path (forms, keyword match, original bullets).
    """


class AIOutputInvalid(Exception):  # noqa: N818 - reads as "the AI output was invalid"
    """The provider answered twice with output that fails the contract schema or its rules.

    Deliberately NOT a subclass of :class:`AIUnavailable`. "No AI configured" may degrade to
    the no-AI path, but bad output from a configured AI must fail closed: the honesty judge in
    particular must not be skipped just because its verdicts were malformed. Callers that want
    to treat both alike catch ``(AIUnavailable, AIOutputInvalid)`` explicitly.
    """
