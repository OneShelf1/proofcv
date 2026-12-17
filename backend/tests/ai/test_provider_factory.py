import inspect
from decimal import Decimal

import pytest

from app.ai import AIProvider, get_provider
from app.ai.claude import ClaudeProvider
from app.ai.log import estimate_cost_usd, record_ai_request
from app.ai.none import NoneProvider
from app.ai.ollama import OllamaProvider
from app.domain import AIOutputInvalid, AIUnavailable, ContactInfo
from tests.ai.conftest import make_settings


@pytest.mark.parametrize(
    ("setting", "cls"),
    [("claude", ClaudeProvider), ("ollama", OllamaProvider), ("none", NoneProvider)],
)
def test_get_provider_follows_ai_provider(setting, cls):
    provider = get_provider(make_settings(ai_provider=setting))
    assert isinstance(provider, cls)
    assert provider.name == setting
    assert isinstance(provider, AIProvider)


def test_get_provider_defaults_to_none(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    from app.config import Settings

    assert isinstance(get_provider(Settings(_env_file=None)), NoneProvider)


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("extract_facts", ("text", "notes")),
        ("job_requirements", ("job",)),
        ("tailor", ([], {}, "startup", 1)),
        ("judge", ([],)),
        ("interview_turn", ({},)),
    ],
)
def test_none_provider_raises_ai_unavailable(method, args):
    provider = NoneProvider()
    with pytest.raises(AIUnavailable):
        getattr(provider, method)(*args)
    with pytest.raises(AIUnavailable):
        getattr(provider.bind(contact=ContactInfo(name="Test Person")), method)(*args)


def test_ai_output_invalid_is_not_an_ai_unavailable():
    # "No AI configured" may degrade; invalid output from a configured AI must fail closed, so
    # an `except AIUnavailable` (e.g. the honesty judge's skip) must not swallow it.
    assert not issubclass(AIOutputInvalid, AIUnavailable)
    assert not issubclass(AIUnavailable, AIOutputInvalid)


def test_contact_info_shape():
    contact = ContactInfo()
    assert (contact.name, contact.email, contact.phone, contact.city, contact.links) == (
        None,
        None,
        None,
        None,
        (),
    )
    with pytest.raises(AttributeError):
        contact.name = "x"  # frozen
    assert hash(ContactInfo(name="A", links=("https://example.com/a",)))


def test_record_ai_request_takes_no_text():
    params = set(inspect.signature(record_ai_request).parameters)
    assert params == {
        "session",
        "purpose",
        "provider",
        "model",
        "tokens_in",
        "tokens_out",
        "user_id",
    }


def test_record_ai_request_without_session_writes_nothing():
    assert (
        record_ai_request(
            None,
            purpose="judge",
            provider="claude",
            model="claude-haiku-5-5",
            tokens_in=1,
            tokens_out=1,
        )
        is None
    )


def test_record_ai_request_adds_a_row(fake_session):
    row = record_ai_request(
        fake_session,
        purpose="tailor",
        provider="claude",
        model="claude-sonnet-5-5",
        tokens_in=1_000_000,
        tokens_out=100_000,
    )
    assert fake_session.added == [row]
    assert row.user_id is None
    assert row.cost_usd == Decimal("3.000000")


def test_cost_estimates():
    assert estimate_cost_usd("claude", "claude-haiku-5-5", 1_000_000, 1_000_000) == Decimal("0.6")
    assert estimate_cost_usd("ollama", "llama-test", 10**9, 10**9) == 0
    assert estimate_cost_usd("claude", "unknown-model", 10, 10) == 0
