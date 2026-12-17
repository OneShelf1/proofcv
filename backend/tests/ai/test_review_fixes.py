"""Regression tests for the AI-layer review findings (honesty, redaction, SDK, logging)."""

import copy
import json
import re

import anthropic
import httpx2
import pytest

import app.ai.base as base
from app.ai.claude import FALLBACK_BETA, ClaudeProvider
from app.ai.log import record_ai_request
from app.ai.schemas import load_schema, schema_for_output
from app.domain import AIOutputInvalid, AIUnavailable
from tests.ai.conftest import (
    CANDIDATES,
    FakeAnthropic,
    claude_response,
    fixture_contact,
    ground_truth,
    make_settings,
    outgoing_text,
)

TAILORED = load_schema("tailor_output")["examples"][0]
JUDGED = load_schema("judge_output")["examples"][0]
REQUIREMENTS = load_schema("job_requirements")["examples"][0]
SONNET = "claude-sonnet-5-5"


def _provider(*responses):
    client = FakeAnthropic(*responses)
    return ClaudeProvider(make_settings(), client=client), client


def _verified_facts(slug):
    facts = []
    for index, fact in enumerate(ground_truth(slug)["facts"]):
        fact = copy.deepcopy(fact)
        fact.update(id=f"fact_{index:03d}", status="verified", visibility="resume")
        facts.append(fact)
    return facts


def _judge_items():
    fact = {
        "id": "fact_b_refunds",
        "text": "Helped build a UPI refund service in Go",
        "metrics": [],
        "skills": ["Go"],
        "status": "verified",
    }
    return [
        {"bullet_index": -1, "text": "Backend engineer in payments.", "facts": [fact]},
        {"bullet_index": 0, "text": "Helped build a UPI refund service.", "facts": [fact]},
        {"bullet_index": 1, "text": "Led the ledger migration.", "facts": [fact]},
    ]


# --- interview honesty ---------------------------------------------------------------------------

PROBE_STATE = {
    "facts": [
        {
            "id": "f1",
            "type": "bullet",
            "text": "Helped build the refund service in Go",
            "skills": ["Go"],
            "metrics": [],
            "status": "verified",
        }
    ],
    "transcript": [
        {"role": "interviewer", "text": "What did you build yourself?"},
        {"role": "candidate", "text": "I wrote the reconciliation job"},
    ],
}


def _proposal(text, skills, quote="I wrote the reconciliation job", metrics=()):
    return {
        "kind": "proposal",
        "proposals": [
            {
                "replaces_fact_id": "f1",
                "text": text,
                "metrics": list(metrics),
                "skills": skills,
                "evidence_quote": quote,
            }
        ],
    }


PROBE_GOOD = _proposal("Wrote the reconciliation job for the refund service in Go", ["Go"])


def _interview(state, *turns):
    provider, client = _provider(*(claude_response(t, model=SONNET) for t in turns))
    return provider.interview_turn(state), client


@pytest.mark.parametrize(
    "bad_turn",
    [
        # The reviewer's probe: Kafka and Kubernetes were never stated.
        _proposal(
            "Led the refund service build in Go, Kafka and Kubernetes; owned the "
            "reconciliation job.",
            ["Go", "Kafka", "Kubernetes"],
        ),
        _proposal("Wrote the reconciliation job in Go on Kafka", ["Go"]),  # tool in text only
        _proposal("Wrote the reconciliation job", ["Go", "Kafka"]),  # skill in list only
        _proposal("Wrote the reconciliation job. PySpark ran it.", ["Go"]),  # mixed case
        _proposal("Wrote the reconciliation job for [redacted]", ["Go"]),  # redaction marker
    ],
)
def test_interview_proposal_cannot_add_skills_or_tools(bad_turn):
    result, client = _interview(PROBE_STATE, bad_turn, PROBE_GOOD)
    assert result == PROBE_GOOD
    assert len(client.calls) == 2  # the bad turn was rejected and retried


def test_interview_probe_fails_closed_when_repeated():
    bad = _proposal(
        "Led the refund service build in Go, Kafka and Kubernetes; owned the reconciliation job.",
        ["Go", "Kafka", "Kubernetes"],
    )
    with pytest.raises(AIOutputInvalid):
        _interview(PROBE_STATE, bad, bad)


def test_interview_proposal_may_use_skills_the_candidate_stated():
    state = copy.deepcopy(PROBE_STATE)
    state["transcript"][-1]["text"] = "I wrote the reconciliation job on kafka consumers"
    turn = _proposal(
        "Wrote the reconciliation job on Kafka consumers",
        ["Go", "Kafka"],
        quote="I wrote the reconciliation job on kafka consumers",
    )
    result, client = _interview(state, turn)
    assert result == turn
    assert len(client.calls) == 1


def test_interview_only_candidate_roles_count_as_answers():
    state = copy.deepcopy(PROBE_STATE)
    state["transcript"] = [
        {"role": "interviewer", "text": "How many refunds did it handle?"},
        {"role": "summary", "text": "The candidate handled 50,000 refunds a day"},
        {"role": "system", "text": "Note: it handled 50,000 refunds a day"},
        {"role": "candidate", "text": "I wrote the reconciliation job"},
    ]
    bad = _proposal(
        "Wrote the reconciliation job that handled 50,000 refunds a day",
        ["Go"],
        quote="The candidate handled 50,000 refunds a day",
        metrics=[{"value": 50000, "unit": "refunds per day"}],
    )
    result, client = _interview(state, bad, PROBE_GOOD)
    assert result == PROBE_GOOD
    assert len(client.calls) == 2
    user_text = client.calls[0][1]["messages"][0]["content"][-1]["text"]
    assert "50,000" not in user_text  # non-candidate turns are not shown as answers either


def test_interview_quote_must_come_from_one_answer():
    state = copy.deepcopy(PROBE_STATE)
    state["transcript"] += [
        {"role": "interviewer", "text": "And then?"},
        {"role": "candidate", "text": "It ran nightly"},
    ]
    stitched = _proposal(
        "Wrote the reconciliation job; it ran nightly",
        ["Go"],
        quote="I wrote the reconciliation job\nIt ran nightly",
    )
    result, client = _interview(state, stitched, PROBE_GOOD)
    assert result == PROBE_GOOD
    assert len(client.calls) == 2


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("versions 1,2,3", {1.0, 2.0, 3.0}),
        ("20,000 refunds", {20000.0}),
        ("1,00,000 users", {100000.0}),
        ("12,34,567 rows", {1234567.0}),
        ("99.9% uptime, p95 120 ms", {99.9, 95.0, 120.0}),
        ("1,2345", {1.0, 2345.0}),
    ],
)
def test_commas_group_digits_only_in_real_groupings(text, numbers):
    assert base._numbers(text) == numbers


def test_listed_numbers_do_not_merge_into_a_metric():
    state = copy.deepcopy(PROBE_STATE)
    quote = "I shipped versions 1,2,3 of the reconciliation job"
    state["transcript"][-1]["text"] = quote
    bad = _proposal(
        "Shipped 123 versions of the reconciliation job",
        ["Go"],
        quote=quote,
        metrics=[{"value": 123, "unit": "versions"}],
    )
    good = _proposal("Shipped versions 1, 2 and 3 of the reconciliation job", ["Go"], quote=quote)
    result, client = _interview(state, bad, good)
    assert result == good
    assert len(client.calls) == 2


# --- judge and tailor output rules ---------------------------------------------------------------


@pytest.mark.parametrize(("supported", "issue"), [(True, "stronger_verb"), (False, "none")])
def test_judge_verdict_that_contradicts_itself_is_retried(supported, issue):
    bad = copy.deepcopy(JUDGED)
    bad["verdicts"][2].update(supported=supported, issue=issue)
    provider, client = _provider(claude_response(bad), claude_response(JUDGED))
    assert provider.judge(_judge_items()) == JUDGED
    assert len(client.calls) == 2


def test_invalid_judge_output_fails_closed_not_as_ai_unavailable():
    """A caller that skips the judge on AIUnavailable must not skip it on bad output."""
    bad = copy.deepcopy(JUDGED)
    bad["verdicts"][2]["supported"] = True  # contradicts issue=stronger_verb
    provider, _client = _provider(claude_response(bad), claude_response(bad))
    skipped = False
    with pytest.raises(AIOutputInvalid):
        try:
            provider.judge(_judge_items())
        except AIUnavailable:
            skipped = True
    assert not skipped


@pytest.mark.parametrize("where", ["summary", "bullet"])
def test_tailor_output_with_redaction_marker_is_retried(where):
    bad = copy.deepcopy(TAILORED)
    if where == "summary":
        bad["summary"]["text"] = "Backend engineer; reach me at [redacted]."
    else:
        bad["sections"][0]["bullets"][0]["text"] += " See [redacted]."
    provider, client = _provider(
        claude_response(bad, model=SONNET), claude_response(TAILORED, model=SONNET)
    )
    facts = _verified_facts(CANDIDATES[0])
    assert provider.tailor(facts, {"title": "Backend"}, "startup", 1) == TAILORED
    assert len(client.calls) == 2


# --- contact data in interview and judge calls ---------------------------------------------------


def _plain_leaks(sent, contact):
    """Contact values in ``sent`` by plain substring / digit-normalised search (no redactor)."""
    lowered = sent.lower()
    letters = re.sub(r"[^a-z]", "", lowered)
    found = []
    for part in contact.name.lower().split():
        if re.search(rf"(?<![a-z]){re.escape(part)}(?![a-z])", lowered):
            found.append(f"name:{part}")
    if contact.name.lower().replace(" ", "") in letters:
        found.append("name:joined")
    local = contact.email.split("@")[0].lower()
    if contact.email.lower() in lowered or local in lowered:
        found.append("email")
    national = re.sub(r"\D", "", contact.phone)[-10:]
    if national in re.sub(r"\D", "", sent):
        found.append("phone")
    for link in contact.links:
        handle = link.rstrip("/").split("/")[-1].lower()
        if handle.replace("-", "") in re.sub(r"[^a-z0-9]", "", lowered):
            found.append(f"link:{handle}")
    return found


@pytest.mark.parametrize("slug", CANDIDATES)
def test_no_contact_data_reaches_the_api_from_interview_or_judge(slug):
    contact = fixture_contact(slug)
    first, last = contact.name.split()[0], contact.name.split()[-1]
    facts = _verified_facts(slug)[:3]
    facts[0]["text"] += f" (by {first}_{last}, {contact.links[0]})"
    state = {
        "facts": facts,
        "transcript": [
            {"role": "interviewer", "text": f"Hi {first}, what did you build?"},
            {
                "role": "candidate",
                "text": f"I'm {contact.name}, call {contact.phone} or mail {contact.email}; "
                f"code at {contact.links[-1]}",
            },
        ],
        "candidate_label": f"{first.lower()}{last.lower()}",
        "notes": {"email": contact.email, "phone": contact.phone.replace(" ", ".")},
    }
    judge_items = [
        {
            "bullet_index": 0,
            "text": f"{contact.name.upper()} built the service",
            "facts": [dict(facts[0], organization=f"{last} Labs")],
        }
    ]
    verdicts = {
        "verdicts": [
            {"bullet_index": 0, "supported": True, "issue": "none", "explanation": "Matches."}
        ]
    }
    provider, client = _provider(
        claude_response({"kind": "done"}, model=SONNET), claude_response(verdicts)
    )
    bound = provider.bind(contact=contact)
    assert bound.interview_turn(state) == {"kind": "done"}
    assert bound.judge(judge_items) == verdicts

    assert len(client.calls) == 2
    for _endpoint, request in client.calls:
        sent = outgoing_text(request)
        assert _plain_leaks(sent, contact) == []


# --- the real SDK request path -------------------------------------------------------------------


def _message_json(payload, model):
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 11, "output_tokens": 7},
    }


def test_requests_serialise_through_the_real_anthropic_sdk():
    """ClaudeProvider -> anthropic.Anthropic -> a mock transport. No network, no real key."""
    seen: list[httpx2.Request] = []
    replies = [_message_json(PROBE_GOOD, SONNET), _message_json(REQUIREMENTS, "claude-haiku-5-5")]

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=replies.pop(0))

    client = anthropic.Anthropic(
        api_key="test-key-not-real",
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    provider = ClaudeProvider(make_settings(), client=client)

    assert provider.interview_turn(PROBE_STATE) == PROBE_GOOD
    assert provider.job_requirements("Backend engineer, Go, PostgreSQL") == REQUIREMENTS

    sonnet, haiku = seen
    assert sonnet.url.path == "/v1/messages"
    assert FALLBACK_BETA in sonnet.headers.get("anthropic-beta", "")
    body = json.loads(sonnet.content)
    assert body["model"] == SONNET
    assert body["fallbacks"] == "default"
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"] == {
        "type": "json_schema",
        "schema": schema_for_output("interview_turn"),
    }
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert "betas" not in body

    assert FALLBACK_BETA not in haiku.headers.get("anthropic-beta", "")
    body = json.loads(haiku.content)
    assert body["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in body and "thinking" not in body
    assert body["output_config"]["effort"] == "low"
    assert body["max_tokens"] >= 16000


# --- usage logging never breaks a call -----------------------------------------------------------


def test_malformed_user_id_is_rejected_before_any_call():
    provider, client = _provider(claude_response(REQUIREMENTS))
    with pytest.raises(ValueError):
        provider.bind(user_id="not-a-uuid")
    with pytest.raises(ValueError):
        provider.job_requirements("Go developer", user_id="not-a-uuid")
    assert client.calls == []


def test_record_ai_request_never_raises(fake_session):
    row = record_ai_request(
        fake_session,
        purpose="judge",
        provider="claude",
        model="claude-haiku-5-5",
        tokens_in=10,
        tokens_out=5,
        user_id="not-a-uuid",
    )
    assert row is not None and row.user_id is None

    class BrokenSession:
        def add(self, _row):
            raise RuntimeError("db down")

    broken = record_ai_request(
        BrokenSession(),
        purpose="judge",
        provider="claude",
        model="claude-haiku-5-5",
        tokens_in=1,
        tokens_out=1,
    )
    assert broken is None
