"""Application settings, read from the environment and the repo-root ``.env.local``.

Secrets are held as ``SecretStr`` so they never show up in a ``repr`` or a log line.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = REPO_ROOT / ".env.local"

APP_VERSION = "0.1.0"
DEFAULT_CORS_ORIGINS = "http://localhost:3000"

_DRIVER_PREFIXES = (
    "postgres://",
    "postgresql://",
    "postgresql+psycopg2://",
    "postgresql+psycopg://",
)


def normalise_database_url(url: str) -> str:
    """Rewrite any Postgres URL so SQLAlchemy uses the psycopg (v3) driver.

    ``postgres://`` and ``postgresql://`` (as Neon and Render hand them out) and
    ``postgresql+psycopg2://`` all become ``postgresql+psycopg://``. Surrounding whitespace and
    one pair of matching quotes (a common paste mistake in a hosting dashboard) are removed.
    The error message never includes the URL, which holds the password.
    """
    url = url.strip()
    if len(url) >= 2 and url[0] == url[-1] and url[0] in "\"'":
        url = url[1:-1].strip()
    for prefix in _DRIVER_PREFIXES:
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    raise ValueError("DATABASE_URL must be a PostgreSQL URL")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        # A rejected value (e.g. a malformed DATABASE_URL) must not be echoed into the
        # ValidationError, which is printed at import time and would leak the password to logs.
        hide_input_in_errors=True,
    )

    # Pooled URL, used by the app. Optional so /health and tests run without a database.
    database_url: SecretStr | None = None
    # Direct (unpooled) URL, preferred for migrations when present.
    database_url_unpooled: SecretStr | None = None

    cors_origins: str = DEFAULT_CORS_ORIGINS
    ai_provider: Literal["claude", "ollama", "none"] = "none"

    encryption_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    # AI models (AI_PROVIDER=claude): Haiku for import and the honesty judge, Sonnet for the
    # interview and tailoring. Ollama is the free local option.
    claude_model_fast: str = "claude-haiku-5-5"
    claude_model_smart: str = "claude-sonnet-5-5"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"

    # Web-app login: signs session tokens (JWT, HS256). Required outside tests.
    jwt_secret: SecretStr | None = None
    session_ttl_minutes: int = 720

    # JobPulse (the real app or jobpulse-stub/), used when POST /resumes gets a job_id.
    jobpulse_base_url: str | None = None
    jobpulse_api_key: SecretStr | None = None

    # GitHub public REST API, no login (overridable for tests).
    github_api_base: str = "https://api.github.com"

    @field_validator("database_url", "database_url_unpooled", mode="before")
    @classmethod
    def _normalise_url(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            return normalise_database_url(value)
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _default_empty_cors(cls, value: object) -> object:
        # An empty env value (e.g. an unset Render dashboard field) falls back to the default
        # instead of silently blocking every browser origin.
        if value is None or (isinstance(value, str) and not value.replace(",", "").strip()):
            return DEFAULT_CORS_ORIGINS
        return value

    @field_validator("ai_provider", mode="before")
    @classmethod
    def _lower_provider(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def sqlalchemy_url(self) -> str:
        """Plain URL for the app engine. Never log the return value."""
        if self.database_url is None:
            raise RuntimeError("DATABASE_URL is not set")
        return self.database_url.get_secret_value()

    def migration_url(self) -> str:
        """Plain URL for Alembic: the direct connection if set, else the pooled one."""
        if self.database_url_unpooled is not None:
            return self.database_url_unpooled.get_secret_value()
        return self.sqlalchemy_url()


@lru_cache
def get_settings() -> Settings:
    return Settings()
