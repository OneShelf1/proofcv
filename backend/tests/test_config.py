import pytest
from pydantic import ValidationError

from app.config import Settings, normalise_database_url


def make_settings(**kwargs) -> Settings:
    # _env_file=None keeps the real .env.local out of unit tests.
    return Settings(_env_file=None, **kwargs)


@pytest.mark.parametrize(
    "raw",
    [
        "postgres://u:p@host/db?sslmode=require",
        "postgresql://u:p@host/db?sslmode=require",
        "postgresql+psycopg2://u:p@host/db?sslmode=require",
        "postgresql+psycopg://u:p@host/db?sslmode=require",
        "  postgresql://u:p@host/db?sslmode=require\n",
        '"postgresql://u:p@host/db?sslmode=require"',
        "'postgresql://u:p@host/db?sslmode=require'",
        ' "postgresql://u:p@host/db?sslmode=require" ',
    ],
)
def test_normalise_database_url(raw):
    assert normalise_database_url(raw) == "postgresql+psycopg://u:p@host/db?sslmode=require"


def test_normalise_rejects_non_postgres():
    with pytest.raises(ValueError):
        normalise_database_url("mysql://u:p@host/db")


def test_settings_normalises_both_urls():
    settings = make_settings(
        database_url="postgresql://u:p@pooled/db",
        database_url_unpooled="postgres://u:p@direct/db",
    )
    assert settings.sqlalchemy_url() == "postgresql+psycopg://u:p@pooled/db"
    assert settings.migration_url() == "postgresql+psycopg://u:p@direct/db"


def test_migration_url_falls_back_to_pooled():
    settings = make_settings(database_url="postgresql://u:p@pooled/db")
    assert settings.migration_url() == "postgresql+psycopg://u:p@pooled/db"


def test_database_url_is_not_in_repr():
    settings = make_settings(database_url="postgresql://u:hunter2@host/db")
    assert "hunter2" not in repr(settings)
    assert "hunter2" not in str(settings.model_dump())


def test_missing_database_url_raises_on_use():
    settings = make_settings()
    assert settings.database_url is None
    with pytest.raises(RuntimeError):
        settings.sqlalchemy_url()


def test_ai_provider_defaults_to_none():
    assert make_settings().ai_provider == "none"


@pytest.mark.parametrize("value", ["claude", "ollama", "none", "Claude", " NONE "])
def test_ai_provider_accepts_allowed_values(value):
    assert make_settings(ai_provider=value).ai_provider == value.strip().lower()


@pytest.mark.parametrize("value", ["openai", "", "gpt"])
def test_ai_provider_rejects_other_values(value):
    with pytest.raises(ValidationError):
        make_settings(ai_provider=value)


def test_ai_provider_from_env(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    assert make_settings().ai_provider == "ollama"
    monkeypatch.setenv("AI_PROVIDER", "bogus")
    with pytest.raises(ValidationError):
        make_settings()


def test_cors_origins_split():
    settings = make_settings(cors_origins="https://a.example, https://b.example ,")
    assert settings.cors_origin_list == ["https://a.example", "https://b.example"]


@pytest.mark.parametrize(
    "bad_url",
    [
        "mysql://u:hunter2@host/db",
        '"mysql://u:hunter2@host/db"',
        "postgresql:/u:hunter2@host/db",
        "\"postgresql://u:hunter2@host/db'",
    ],
)
def test_invalid_database_url_does_not_leak_password(bad_url):
    with pytest.raises(ValidationError) as excinfo:
        make_settings(database_url=bad_url)
    error = excinfo.value
    assert "hunter2" not in str(error)
    assert "hunter2" not in repr(error)
    # error.errors() still carries the raw input (pydantic, by design); never log it.


def test_invalid_database_url_from_env_does_not_leak_password(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "mysql://u:hunter2@host/db")
    with pytest.raises(ValidationError) as excinfo:
        make_settings()
    assert "hunter2" not in str(excinfo.value)


@pytest.mark.parametrize("value", ["", "   ", " , "])
def test_empty_cors_origins_falls_back_to_default(value):
    assert make_settings(cors_origins=value).cors_origin_list == ["http://localhost:3000"]


def test_empty_cors_origins_env_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "")
    assert make_settings().cors_origin_list == ["http://localhost:3000"]
