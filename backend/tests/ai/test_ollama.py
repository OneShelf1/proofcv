import json

import httpx
import pytest
import respx

from app.ai import prompts
from app.ai.ollama import OllamaProvider
from app.ai.redact import find_contact_data
from app.ai.schemas import load_schema, schema_for_output
from app.domain import AIOutputInvalid, AIUnavailable
from tests.ai.conftest import CANDIDATES, fixture_contact, make_settings

CHAT_URL = "http://ollama.test:11434/api/chat"
EXTRACTED = load_schema("extracted_facts")["examples"][0]
REQUIREMENTS = load_schema("job_requirements")["examples"][0]


def _reply(payload, *, done_reason="stop"):
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return httpx.Response(
        200,
        json={
            "model": "llama-test",
            "message": {"role": "assistant", "content": content},
            "done": True,
            "done_reason": done_reason,
            "prompt_eval_count": 210,
            "eval_count": 55,
        },
    )


@pytest.fixture
def provider():
    return OllamaProvider(make_settings(ai_provider="ollama"))


@respx.mock
def test_request_shape(provider):
    route = respx.post(CHAT_URL).mock(return_value=_reply(EXTRACTED))

    assert (
        provider.extract_facts("Software Engineer, Kestrel Payments", "notes") == EXTRACTED["facts"]
    )

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == "llama-test"
    assert body["format"] == schema_for_output("extracted_facts")
    assert body["stream"] is False
    assert body["messages"][0] == {"role": "system", "content": prompts.EXTRACT_FACTS_SYSTEM}
    assert body["messages"][1]["role"] == "user"
    assert "Kestrel Payments" in body["messages"][1]["content"]


@respx.mock
def test_tailor_sends_profile_and_job_in_one_user_message(provider):
    tailored = load_schema("tailor_output")["examples"][0]
    route = respx.post(CHAT_URL).mock(return_value=_reply(tailored))
    facts = [
        {"id": "f1", "type": "skill", "text": "Go", "status": "verified", "evidence": "Skills: Go"}
    ]
    assert provider.tailor(facts, {"title": "Backend"}, "startup", 1) == tailored
    body = json.loads(route.calls.last.request.content)
    assert body["format"] == schema_for_output("tailor_output")
    user = body["messages"][1]["content"]
    assert "<profile>" in user and "<job>" in user
    assert "Skills: Go" not in user  # evidence is never sent


@respx.mock
@pytest.mark.parametrize("slug", CANDIDATES)
def test_contact_data_is_redacted(provider, slug):
    contact = fixture_contact(slug)
    route = respx.post(CHAT_URL).mock(return_value=_reply(EXTRACTED))
    text = f"{contact.name} | {contact.phone} | {contact.email} | {' | '.join(contact.links)}"
    provider.bind(contact=contact).extract_facts(text, "resume_pdf")
    sent = route.calls.last.request.content.decode()
    assert find_contact_data(sent, contact) == []
    assert contact.email not in sent


@respx.mock
def test_retry_once_then_succeed(provider):
    route = respx.post(CHAT_URL).mock(side_effect=[_reply("{oops"), _reply(REQUIREMENTS)])
    assert provider.job_requirements("Go developer") == REQUIREMENTS
    assert route.call_count == 2
    retry = json.loads(route.calls[1].request.content)["messages"][1]["content"]
    assert prompts.RETRY_NOTE in retry


@respx.mock
def test_invalid_twice_raises(provider):
    bad = {"must_have": "Go"}
    respx.post(CHAT_URL).mock(side_effect=[_reply(bad), _reply(bad)])
    with pytest.raises(AIOutputInvalid):
        provider.job_requirements("Go developer")


@respx.mock
def test_truncated_output_is_invalid(provider):
    respx.post(CHAT_URL).mock(
        side_effect=[_reply(REQUIREMENTS, done_reason="length"), _reply(REQUIREMENTS)]
    )
    assert provider.job_requirements("Go developer") == REQUIREMENTS


@respx.mock
def test_unreachable_raises_ai_unavailable(provider):
    respx.post(CHAT_URL).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(AIUnavailable):
        provider.job_requirements("Go developer")


@respx.mock
def test_server_error_raises_ai_unavailable(provider):
    respx.post(CHAT_URL).mock(return_value=httpx.Response(500, json={"error": "model not found"}))
    with pytest.raises(AIUnavailable) as caught:
        provider.job_requirements("Go developer")
    assert not isinstance(caught.value, AIOutputInvalid)


@respx.mock
def test_usage_is_logged(provider, fake_session):
    respx.post(CHAT_URL).mock(return_value=_reply(REQUIREMENTS))
    provider.job_requirements("Go developer", session=fake_session)
    [row] = fake_session.added
    assert (row.provider, row.model, row.purpose) == ("ollama", "llama-test", "job_requirements")
    assert (row.tokens_in, row.tokens_out) == (210, 55)
    assert row.cost_usd == 0
