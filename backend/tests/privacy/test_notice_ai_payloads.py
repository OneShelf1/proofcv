"""``sent_to_ai`` in PRIVACY_FIELDS, checked against what a provider is really sent.

Every column of the tables whose data feeds an AI call gets a unique marker value. The stored
rows are then handed to the AI layer the way the app hands them over (importer text to
``extract_facts``, fact rows to ``tailor`` and ``interview_turn``, the draft's lines through
the real honesty pipeline to ``judge``). A spy provider captures each outgoing request at
``_complete`` (after contact redaction) and stops it, so nothing is ever sent anywhere. A
column is "sent" if its marker is in any captured request; that set must equal the notice.

All values are fictional.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from typing import Any

import pytest

from app.ai.base import AICall, BaseProvider, RawCompletion
from app.db.base import Base
from app.domain import AIUnavailable, ContactInfo
from app.honesty import check_draft
from app.privacy.notice import PRIVACY_FIELDS

# Tables whose stored values are handed to the AI layer anywhere in the app.
FED_TABLES = ("sources", "facts", "resumes", "interview_sessions")
# Enum/number columns cannot carry a text marker; they are checked by key below.
UNMARKABLE = {
    ("facts", "type"),
    ("facts", "status"),
    ("facts", "visibility"),
    ("facts", "confidence"),
}


class _CapturedError(Exception):
    """Raised by the spy instead of sending."""


class SpyProvider(BaseProvider):
    name = "spy"

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[AICall] = []

    def model_for(self, tier):  # noqa: ARG002 - fixed fake model
        return "spy-model"

    def _complete(self, call: AICall) -> RawCompletion:
        self.calls.append(call)
        raise _CapturedError(call.purpose)


def marker(table: str, column: str) -> str:
    """A letters-only token (no digits, so redaction never mistakes it for a phone number)."""
    digest = hashlib.sha256(f"{table}.{column}".encode()).hexdigest()[:10]
    return "zqmark" + "".join(chr(ord("a") + int(c, 16) % 26) for c in digest)


def _rows() -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for table in FED_TABLES:
        rows[table] = {c.name: marker(table, c.name) for c in Base.metadata.tables[table].columns}
    fact = rows["facts"]
    fact.update(
        type="language",
        status="verified",
        visibility="resume",
        confidence=0.5,
        metrics=[{"value": 7, "unit": marker("facts", "metrics")}],
        skills=[marker("facts", "skills")],
    )
    resume = rows["resumes"]
    # A line that repeats its cited fact word for word, so the code checks let it reach the
    # judge, plus the resume's own marker so the stored line is told apart from the fact.
    resume["sections"] = [
        {
            "name": "Experience",
            "bullets": [
                {
                    "text": f"{fact['text']} {marker('resumes', 'sections')}",
                    "fact_ids": [fact["id"]],
                }
            ],
        }
    ]
    resume["summary"] = {
        "text": f"{fact['text']} {marker('resumes', 'summary')}",
        "fact_ids": [fact["id"]],
    }
    interview = rows["interview_sessions"]
    interview["state"] = {
        "transcript": [
            {"role": "interviewer", "text": "What did you build?"},
            {"role": "candidate", "text": marker("interview_sessions", "state")},
        ],
    }
    return rows


def _send_everything(provider: SpyProvider, rows: dict[str, dict[str, Any]]) -> None:
    fact = rows["facts"]
    resume = rows["resumes"]
    contact = ContactInfo(name="Ananya Kulkarni", email="ananya.kulkarni@example.com")
    attempts = [
        lambda: provider.extract_facts(rows["sources"]["extracted_text"], "pdf", contact=contact),
        lambda: provider.tailor([fact], {"title": "Backend Engineer"}, "startup", 1),
        lambda: provider.interview_turn({**rows["interview_sessions"]["state"], "facts": [fact]}),
    ]
    for attempt in attempts:
        with pytest.raises(_CapturedError):
            attempt()

    # The judge is reached through the real honesty pipeline (app.honesty.check_draft).
    draft = {
        "summary": resume["summary"],
        "sections": resume["sections"],
        "selected_fact_ids": [fact["id"]],
        "keyword_coverage": {"covered": [], "missing": []},
        "gaps": [],
    }
    before = len(provider.calls)
    with contextlib.suppress(_CapturedError, AIUnavailable):
        check_draft(draft, {fact["id"]: fact}, provider, contact=contact)
    assert len(provider.calls) == before + 1, "the honesty pipeline never called the judge"
    assert provider.calls[-1].purpose == "judge"


@pytest.fixture
def captured() -> tuple[dict[str, dict[str, Any]], list[AICall]]:
    rows = _rows()
    provider = SpyProvider()
    _send_everything(provider, rows)
    return rows, provider.calls


def _payload_texts(calls: list[AICall]) -> list[str]:
    return [text for call in calls for text in (*call.cached_blocks, call.user)]


def test_sent_to_ai_flag_matches_the_real_provider_payloads(captured):
    _rows_, calls = captured
    texts = [text for call in calls for text in call.outgoing_texts()]
    sent = {
        (table, column.name)
        for table in FED_TABLES
        for column in Base.metadata.tables[table].columns
        if (table, column.name) not in UNMARKABLE
        and any(marker(table, column.name) in text for text in texts)
    }
    notice = {
        (f.table, f.column)
        for f in PRIVACY_FIELDS
        if f.sent_to_ai and (f.table, f.column) not in UNMARKABLE
    }
    assert sent == notice, {"sent_not_in_notice": sent - notice, "notice_not_sent": notice - sent}


def test_enum_fact_fields_match_the_payloads(captured):
    rows, calls = captured
    payload = "\n".join(_payload_texts(calls))
    flags = {(f.table, f.column): f.sent_to_ai for f in PRIVACY_FIELDS}
    fact = rows["facts"]
    for column in ("type", "status", "visibility", "confidence"):
        pair = f'"{column}": {json.dumps(fact[column])}'
        assert (pair in payload) == flags[("facts", column)], column


def test_no_table_outside_the_fed_ones_is_marked_sent():
    others = {(f.table, f.column) for f in PRIVACY_FIELDS if f.sent_to_ai} - {
        (f.table, f.column) for f in PRIVACY_FIELDS if f.table in FED_TABLES
    }
    assert others == set()
