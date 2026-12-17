"""AI_PROVIDER=claude: the Anthropic Messages API.

- claude-haiku-5-5 (``claude_model_fast``) for extract_facts, job_requirements and judge;
  claude-sonnet-5-5 (``claude_model_smart``) for tailor and interview_turn.
- Structured outputs: ``output_config.format`` carries the contract schema, stripped of the
  keywords structured outputs do not support; the answer is validated against the full schema.
- Prompt caching: ``cache_control`` on the stable system prompt and on the profile block.
- Adaptive thinking (``thinking: {"type": "adaptive"}``) with an explicit effort for tailor and
  the interview; on the Haiku calls thinking is left at the model default with a set effort.
- Sonnet calls opt into server-side refusal fallbacks (``fallbacks: "default"``), so a policy
  decline is re-run on the fallback model inside the same call.
"""

from __future__ import annotations

import logging
from typing import Any

import anthropic

from app.ai.base import AICall, BaseProvider, RawCompletion, Tier
from app.ai.schemas import schema_for_output
from app.config import Settings
from app.domain import AIUnavailable

logger = logging.getLogger("proofcv.ai")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept the server-side ``fallbacks`` parameter (Haiku 5.5 has none).
_FALLBACK_MODELS = frozenset({"claude-sonnet-5-5"})
_CACHE = {"type": "ephemeral"}

# These calls run inside synchronous API requests (POST /resumes, the interview), so the SDK's
# 10-minute default is far too long. Timeouts are retried by the SDK, and the pipeline makes at
# most 2 attempts, so the worst case is 2 x (1 + MAX_RETRIES) x 120 s = 8 minutes; a normal
# failure (connection refused, 5xx) surfaces in seconds as AIUnavailable.
REQUEST_TIMEOUT = anthropic.Timeout(120.0, connect=10.0)
MAX_RETRIES = 1


class ClaudeProvider(BaseProvider):
    name = "claude"

    def __init__(self, settings: Settings | None = None, client: Any | None = None):
        super().__init__(settings)
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            key = self.settings.anthropic_api_key
            try:
                self._client = anthropic.Anthropic(
                    api_key=key.get_secret_value() if key is not None else None,
                    timeout=REQUEST_TIMEOUT,
                    max_retries=MAX_RETRIES,
                )
            except anthropic.AnthropicError as exc:
                raise AIUnavailable(f"Claude client unavailable: {type(exc).__name__}") from exc
        return self._client

    def model_for(self, tier: Tier) -> str:
        if tier == "smart":
            return self.settings.claude_model_smart
        return self.settings.claude_model_fast

    def build_request(self, call: AICall) -> dict[str, Any]:
        """Keyword arguments for ``messages.create`` (exposed for tests and debugging)."""
        model = self.model_for(call.tier)
        content: list[dict[str, Any]] = [
            {"type": "text", "text": block, "cache_control": dict(_CACHE)}
            for block in call.cached_blocks
        ]
        content.append({"type": "text", "text": call.user})
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": call.max_tokens,
            "system": [{"type": "text", "text": call.system, "cache_control": dict(_CACHE)}],
            "messages": [{"role": "user", "content": content}],
            "output_config": {
                "effort": call.effort,
                "format": {"type": "json_schema", "schema": schema_for_output(call.schema_name)},
            },
        }
        if call.thinking:
            request["thinking"] = {"type": "adaptive"}
        if model in _FALLBACK_MODELS:
            request["betas"] = [FALLBACK_BETA]
            request["fallbacks"] = "default"
        return request

    def _complete(self, call: AICall) -> RawCompletion:
        request = self.build_request(call)
        try:
            if "betas" in request:
                response = self.client.beta.messages.create(**request)
            else:
                response = self.client.messages.create(**request)
        except anthropic.APIStatusError as exc:
            # Only the class and status: API error bodies are not logged or re-raised.
            logger.warning("claude call failed: %s %s", type(exc).__name__, exc.status_code)
            raise AIUnavailable(f"Claude API error {exc.status_code}") from None
        except anthropic.APIConnectionError as exc:
            logger.warning("claude unreachable: %s", type(exc).__name__)
            raise AIUnavailable("Claude API unreachable") from None
        except anthropic.AnthropicError as exc:
            logger.warning("claude client error: %s", type(exc).__name__)
            raise AIUnavailable("Claude client error") from None

        usage = response.usage
        tokens_in = (
            (getattr(usage, "input_tokens", 0) or 0)
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        )
        tokens_out = getattr(usage, "output_tokens", 0) or 0
        text = next(
            (block.text for block in response.content if getattr(block, "type", None) == "text"),
            None,
        )
        complete = response.stop_reason not in {"refusal", "max_tokens"}
        return RawCompletion(
            text=text,
            model=getattr(response, "model", None) or request["model"],
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            complete=complete,
        )
