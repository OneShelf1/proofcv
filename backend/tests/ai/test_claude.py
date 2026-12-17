import copy
import json

import anthropic
import httpx2
import pytest

import app.ai.base as base
from app.ai import prompts
from app.ai.claude import FALLBACK_BETA, ClaudeProvider
from app.ai.redact import ContactDataLeak, find_contact_data
from app.ai.schemas import load_schema, schema_for_output
from app.db.models import AIRequest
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

EXTRACTED = load_schema("extracted_facts")["examples"][0]
TAILORED = load_schema("tailor_output")["examples"][0]
JUDGED = load_schema("judge_output")["examples"][0]
REQUIREMENTS = load_schema("job_requirements")["examples"][0]


def _provider(*responses, settings=None):
    client = FakeAnthropic(*responses)
    return ClaudeProvider(settings or make_settings(), client=client), client


def _verified_facts(slug):
    facts = []
    for index, fact in enumerate(ground_truth(slug)["facts"]):
        fact = copy.deepcopy(fact)
        # Fixture ids embed the fixture slug (which holds a first name); use neutral ids.
        fact.update(
            id=f"fact_{index:03d}",
            status="verified",
            visibility="resume",
            evidence=fact.get("source_quote"),
        )
        facts.append(fact)
    return facts


def _judge_items():
    fact = {
        "id": "fact_b_refunds",
        "text": "Helped build a UPI refund service in Go",
        "metrics": [],
        "skills": ["Go"],
        "status": "verified",
        "evidence": "x",
    }
    return [
        {"bullet_index": -1, "text": "Backend engineer in payments.", "facts": [fact]},
        {"bullet_index": 0, "text": "Helped build a UPI refund service.", "facts": [fact]},
        {"bullet_index": 1, "text": "Led the ledger migration.", "facts": [fact]},
    ]


# --- request shape -----------------------------------------------------------------------------


def test_extract_facts_uses_haiku_structured_output_and_cached_system():
    provider, client = _provider(claude_response(EXTRACTED))

    facts = provider.extract_facts("Software Engineer, Kestrel Payments", "resume_pdf")

    assert facts == EXTRACTED["facts"]
    [(endpoint, request)] = client.calls
    assert endpoint == "messages"  # Haiku: plain Messages API, no fallback beta
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"]["format"] == {
        "type": "json_schema",
        "schema": schema_for_output("extracted_facts"),
    }
    assert request["output_config"]["effort"] in {"low", "medium", "high"}
    assert "thinking" not in request and "betas" not in request
    assert request["system"] == [
        {
            "type": "text",
            "text": prompts.EXTRACT_FACTS_SYSTEM,
            "cache_control": {"type": "ephemeral"},
        }
    ]
    [message] = request["messages"]
    assert message["role"] == "user"
    assert "Kestrel Payments" in message["content"][-1]["text"]
    assert "budget_tokens" not in json.dumps(request)
    assert "temperature" not in request


def test_job_requirements_uses_haiku():
    provider, client = _provider(claude_response(REQUIREMENTS))
    assert provider.job_requirements("Backend engineer, Go, PostgreSQL") == REQUIREMENTS
    request = client.calls[0][1]
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"]["format"]["schema"] == schema_for_output("job_requirements")
    # Thinking is on by default on Haiku 5.5; a long JD must not hit max_tokens.
    assert request["max_tokens"] >= 16000


def test_tailor_uses_sonnet_adaptive_thinking_fallbacks_and_caches_profile():
    slug = CANDIDATES[0]
    facts = _verified_facts(slug)
    facts[0]["status"] = "unverified"
    facts[1]["visibility"] = "private"
    provider, client = _provider(claude_response(TAILORED, model="claude-sonnet-5-5"))

    draft = provider.tailor(facts, {"requirements": REQUIREMENTS}, "startup", 1)

    assert draft == TAILORED
    [(endpoint, request)] = client.calls
    assert endpoint == "beta.messages"
    assert request["model"] == "claude-sonnet-5-5"
    assert request["thinking"] == {"type": "adaptive"}
    assert request["betas"] == [FALLBACK_BETA]
    assert request["fallbacks"] == "default"
    assert request["output_config"]["effort"] == "high"
    assert request["output_config"]["format"]["schema"] == schema_for_output("tailor_output")
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert request["system"][0]["text"] == prompts.TAILOR_SYSTEM

    profile, volatile = request["messages"][0]["content"]
    assert profile["cache_control"] == {"type": "ephemeral"}
    assert "<profile>" in profile["text"]
    assert "cache_control" not in volatile  # the job varies, so it sits after the breakpoint
    assert "max_pages: 1" in volatile["text"] and "Audience: startup" in volatile["text"]

    sent = json.loads(profile["text"].split("<profile>\n", 1)[1].rsplit("\n</profile>", 1)[0])
    sent_ids = {f["id"] for f in sent}
    assert facts[0]["id"] not in sent_ids  # unverified
    assert facts[1]["id"] not in sent_ids  # private
    assert len(sent_ids) == len(facts) - 2
    assert all(set(f) <= set(base._FACT_FIELDS_FOR_AI) for f in sent)  # no evidence/status


def test_tailor_profile_block_is_byte_stable_for_caching():
    facts = _verified_facts(CANDIDATES[0])
    provider, client = _provider(
        claude_response(TAILORED, model="claude-sonnet-5-5"),
        claude_response(TAILORED, model="claude-sonnet-5-5"),
    )
    provider.tailor(facts, {"title": "Job A"}, "startup", 1)
    provider.tailor(list(reversed(facts)), {"title": "Job B"}, "gcc", 2)
    first, second = (call[1]["messages"][0]["content"][0]["text"] for call in client.calls)
    assert first == second


def test_tailor_without_verified_facts_makes_no_call():
    provider, client = _provider()
    draft = provider.tailor([{"id": "f1", "text": "x", "status": "unverified"}], {}, "mnc", 1)
    assert draft["summary"] is None and draft["sections"] == []
    assert client.calls == []


def test_judge_uses_haiku_and_checks_one_verdict_per_line():
    provider, client = _provider(claude_response(JUDGED))
    assert provider.judge(_judge_items()) == JUDGED
    request = client.calls[0][1]
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"]["format"]["schema"] == schema_for_output("judge_output")
    assert '"bullet_index": 1' in request["messages"][0]["content"][-1]["text"]
    assert '"evidence"' not in request["messages"][0]["content"][-1]["text"]


def test_judge_with_no_items_makes_no_call():
    provider, client = _provider()
    assert provider.judge([]) == {"verdicts": []}
    assert client.calls == []


def test_interview_uses_sonnet_and_caches_profile():
    turn = {
        "kind": "question",
        "target_fact_id": "f1",
        "question": "What part of the refund service did you build yourself?",
    }
    provider, client = _provider(claude_response(turn, model="claude-sonnet-5-5"))
    state = {
        "facts": [
            {
                "id": "f1",
                "type": "bullet",
                "text": "Worked on refund service",
                "status": "unverified",
            }
        ],
        "transcript": [],
        "focus_fact_ids": ["f1"],
    }
    assert provider.interview_turn(state) == turn
    request = client.calls[0][1]
    assert request["model"] == "claude-sonnet-5-5"
    assert request["thinking"] == {"type": "adaptive"}
    assert request["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert request["output_config"]["format"]["schema"] == schema_for_output("interview_turn")
    assert "Ask one question at a time" in request["system"][0]["text"]
    assert "Never suggest a number" in request["system"][0]["text"]
    assert "does not know" in request["system"][0]["text"]


def test_sdk_client_is_built_from_settings(monkeypatch):
    built = {}

    def factory(**kwargs):
        built.update(kwargs)
        return FakeAnthropic(claude_response(REQUIREMENTS))

    monkeypatch.setattr("app.ai.claude.anthropic.Anthropic", factory)
    provider = ClaudeProvider(make_settings(anthropic_api_key="sk-test-fake"))
    provider.job_requirements("Go developer")
    assert built["api_key"] == "sk-test-fake"
    # Request-path calls must not inherit the SDK's 10-minute default.
    assert built["timeout"].read == 120.0
    assert built["timeout"].connect == 10.0
    assert built["max_retries"] == 1


def test_model_names_come_from_settings():
    settings = make_settings(
        claude_model_fast="claude-haiku-x", claude_model_smart="claude-sonnet-x"
    )
    provider, client = _provider(claude_response(REQUIREMENTS), settings=settings)
    provider.job_requirements("Go developer")
    assert client.calls[0][1]["model"] == "claude-haiku-x"


# --- redaction ---------------------------------------------------------------------------------


@pytest.mark.parametrize("slug", CANDIDATES)
def test_no_contact_data_reaches_the_api(slug):
    contact = fixture_contact(slug)
    leak_text = (
        f"{contact.name}\n{contact.city} | {contact.phone} | {contact.email} | "
        + " | ".join(contact.links)
        + "\nSoftware Engineer, Kestrel Payments"
    )
    facts = _verified_facts(slug)
    facts[0]["text"] += f" (contact {contact.email}, {contact.links[-1]})"
    provider, client = _provider(
        claude_response(EXTRACTED),
        claude_response(TAILORED, model="claude-sonnet-5-5"),
        claude_response(REQUIREMENTS),
    )
    bound = provider.bind(contact=contact)

    bound.extract_facts(leak_text, "resume_pdf")
    bound.tailor(facts, {"description": f"Apply to {contact.email}"}, "startup", 1)
    provider.job_requirements(f"Recruiter: {contact.phone}, {contact.email}", contact=contact)

    assert len(client.calls) == 3
    for _endpoint, request in client.calls:
        sent = outgoing_text(request)
        assert find_contact_data(sent, contact) == []
        lowered = sent.lower()
        assert contact.email.lower() not in lowered
        assert contact.name.split()[0].lower() not in lowered
        for link in contact.links:
            assert link.rstrip("/").split("/")[-1].lower() not in lowered
    assert "Kestrel Payments" in outgoing_text(client.calls[0][1])


def test_unknown_contact_patterns_are_redacted_without_a_contact_record():
    provider, client = _provider(claude_response(EXTRACTED))
    provider.extract_facts("Mail x.y@example.org or +91 01234 56789, linkedin.com/in/x-y", "notes")
    sent = outgoing_text(client.calls[0][1])
    assert find_contact_data(sent, None) == []
    assert "[redacted]" in sent


def test_assert_no_contact_data_blocks_the_call_if_redaction_fails(monkeypatch):
    contact = fixture_contact(CANDIDATES[0])
    monkeypatch.setattr(base, "redact_contacts", lambda text, _contact: text)
    provider, client = _provider(claude_response(EXTRACTED))
    with pytest.raises(ContactDataLeak):
        provider.extract_facts(f"Email: {contact.email}", "notes", contact=contact)
    assert client.calls == []


# --- validation and retry ----------------------------------------------------------------------


def test_invalid_output_is_retried_once():
    provider, client = _provider(claude_response("not json {"), claude_response(EXTRACTED))
    assert provider.extract_facts("text", "notes") == EXTRACTED["facts"]
    assert len(client.calls) == 2
    retry_text = client.calls[1][1]["messages"][0]["content"][-1]["text"]
    assert prompts.RETRY_NOTE in retry_text
    # The cached prefix (system prompt) is identical on the retry.
    assert client.calls[0][1]["system"] == client.calls[1][1]["system"]


def test_schema_invalid_twice_raises_ai_output_invalid():
    bad = {"facts": [{"type": "skill", "text": "Go"}]}  # missing required fields
    provider, client = _provider(claude_response(bad), claude_response(bad))
    with pytest.raises(AIOutputInvalid) as caught:
        provider.extract_facts("text", "notes")
    # Not an AIUnavailable: bad output must fail closed, not degrade to the no-AI path.
    assert not isinstance(caught.value, AIUnavailable)
    assert len(client.calls) == 2


def test_full_schema_limits_are_checked_even_though_not_sent():
    fact = copy.deepcopy(EXTRACTED["facts"][0])
    fact["confidence"] = 7  # maximum 1 is stripped from the sent schema
    provider, client = _provider(claude_response({"facts": [fact]}), claude_response(EXTRACTED))
    assert provider.extract_facts("text", "notes") == EXTRACTED["facts"]
    assert len(client.calls) == 2


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_refusal_or_truncation_counts_as_invalid(stop_reason):
    provider, client = _provider(
        claude_response(EXTRACTED, stop_reason=stop_reason), claude_response(EXTRACTED)
    )
    assert provider.extract_facts("text", "notes") == EXTRACTED["facts"]
    assert len(client.calls) == 2


def test_judge_missing_a_verdict_is_retried():
    partial = {"verdicts": JUDGED["verdicts"][:2]}
    provider, client = _provider(claude_response(partial), claude_response(JUDGED))
    assert provider.judge(_judge_items()) == JUDGED
    assert len(client.calls) == 2


INTERVIEW_STATE = {
    "facts": [
        {
            "id": "f1",
            "type": "bullet",
            "text": "Worked on the refund service",
            "metrics": [],
            "status": "unverified",
        }
    ],
    "transcript": [
        {"role": "interviewer", "text": "What did you build yourself?"},
        {
            "role": "candidate",
            "text": "I wrote the reconciliation job, it matches 20,000 refunds a day",
        },
    ],
}


@pytest.mark.parametrize(
    "bad_turn",
    [
        {
            "kind": "question",
            "target_fact_id": "f1",
            "question": "Did it cut refund time by about 40%?",
        },  # suggests a number
        {"kind": "question", "question": "What did you do?"},  # no target
        {"kind": "question", "target_fact_id": "nope", "question": "What did you do?"},
        {"kind": "proposal", "proposals": []},
        {"kind": "done", "question": "Anything else?"},
        {
            "kind": "proposal",
            "proposals": [
                {
                    "replaces_fact_id": None,
                    "text": "Wrote a job",
                    "metrics": [],
                    "skills": [],
                    "evidence_quote": "I wrote the reconciliation job",
                }
            ],
        },  # new fact, no target
        {
            "kind": "proposal",
            "proposals": [
                {
                    "replaces_fact_id": "f1",
                    "text": "Wrote a job",
                    "metrics": [],
                    "skills": [],
                    "evidence_quote": "I single-handedly rebuilt it",
                }
            ],
        },  # quote not in the answers
        {
            "kind": "proposal",
            "proposals": [
                {
                    "replaces_fact_id": "f1",
                    "text": "Matches 50,000 refunds a day",
                    "metrics": [{"value": 50000, "unit": "refunds per day"}],
                    "skills": [],
                    "evidence_quote": "it matches 20,000 refunds a day",
                }
            ],
        },  # inflated number
    ],
)
def test_interview_rules_beyond_the_schema_are_enforced(bad_turn):
    good = {
        "kind": "proposal",
        "proposals": [
            {
                "replaces_fact_id": "f1",
                "text": "Wrote the reconciliation job that matches 20,000 refunds a day",
                "metrics": [{"value": 20000, "unit": "refunds per day"}],
                "skills": [],
                "evidence_quote": "I wrote the reconciliation job, it matches 20,000 refunds a day",
            }
        ],
    }
    provider, client = _provider(
        claude_response(bad_turn, model="claude-sonnet-5-5"),
        claude_response(good, model="claude-sonnet-5-5"),
    )
    assert provider.interview_turn(INTERVIEW_STATE) == good
    assert len(client.calls) == 2


def test_interview_question_may_repeat_numbers_from_the_fact():
    state = copy.deepcopy(INTERVIEW_STATE)
    state["facts"][0]["text"] = "Cut refund time from 48 hours to 6 hours"
    turn = {
        "kind": "question",
        "target_fact_id": "f1",
        "question": "How did the refund time go from 48 hours to 6 hours?",
    }
    provider, client = _provider(claude_response(turn, model="claude-sonnet-5-5"))
    assert provider.interview_turn(state) == turn
    assert len(client.calls) == 1


# --- errors ------------------------------------------------------------------------------------


def _request():
    return httpx2.Request("POST", "https://api.anthropic.example/v1/messages")


@pytest.mark.parametrize(
    "error",
    [
        anthropic.APIConnectionError(request=_request()),
        anthropic.APITimeoutError(request=_request()),
        anthropic.InternalServerError(
            "overloaded", response=httpx2.Response(529, request=_request()), body=None
        ),
        anthropic.AuthenticationError(
            "bad key", response=httpx2.Response(401, request=_request()), body=None
        ),
    ],
)
def test_api_failures_raise_ai_unavailable(error):
    provider, client = _provider(error)
    with pytest.raises(AIUnavailable) as caught:
        provider.job_requirements("Go developer")
    assert not isinstance(caught.value, AIOutputInvalid)
    assert len(client.calls) == 1  # the SDK already retries; no second layer here


# --- usage log ---------------------------------------------------------------------------------


def test_each_attempt_is_logged_without_prompt_text(fake_session):
    contact = fixture_contact(CANDIDATES[0])
    source = f"{contact.name} | {contact.email}\nSoftware Engineer, Kestrel Payments since 2022"
    provider, _client = _provider(
        claude_response("{}", input_tokens=500, output_tokens=7),
        claude_response(EXTRACTED, input_tokens=520, output_tokens=300, cache_read=80),
    )
    user_id = "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"
    provider.bind(contact=contact, session=fake_session, user_id=user_id).extract_facts(
        source, "resume_pdf"
    )

    assert len(fake_session.added) == 2
    first, second = fake_session.added
    assert all(isinstance(row, AIRequest) for row in fake_session.added)
    assert (first.purpose, first.provider, first.model) == (
        "extract_facts",
        "claude",
        "claude-haiku-5-5",
    )
    assert (first.tokens_in, first.tokens_out) == (500, 7)
    assert (second.tokens_in, second.tokens_out) == (600, 300)
    assert str(second.user_id) == user_id

    columns = {c.name for c in AIRequest.__table__.columns}
    assert columns == {
        "id",
        "user_id",
        "purpose",
        "provider",
        "model",
        "tokens_in",
        "tokens_out",
        "cost_usd",
        "created_at",
    }
    for row in fake_session.added:
        for column in columns:
            value = getattr(row, column)
            if isinstance(value, str):
                assert "Kestrel" not in value
                assert contact.email not in value
                assert contact.name not in value
                assert len(value) <= 100
