"""AI_PROVIDER=ollama: a local model through Ollama's ``/api/chat``.

Same prompts and schemas as Claude. The contract schema (stripped the same way) goes in
``format`` so Ollama constrains the output; the answer is still validated in full.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.ai.base import AICall, BaseProvider, RawCompletion, Tier
from app.ai.schemas import schema_for_output
from app.config import Settings
from app.domain import AIUnavailable

logger = logging.getLogger("proofcv.ai")

DEFAULT_TIMEOUT = httpx.Timeout(180.0, connect=5.0)


class OllamaProvider(BaseProvider):
    name = "ollama"

    def __init__(self, settings: Settings | None = None, client: httpx.Client | None = None):
        super().__init__(settings)
        self._client = client

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=DEFAULT_TIMEOUT)
        return self._client

    def model_for(self, tier: Tier) -> str:
        return self.settings.ollama_model

    @property
    def chat_url(self) -> str:
        return self.settings.ollama_base_url.rstrip("/") + "/api/chat"

    def build_request(self, call: AICall) -> dict[str, Any]:
        user = "\n\n".join((*call.cached_blocks, call.user))
        return {
            "model": self.model_for(call.tier),
            "messages": [
                {"role": "system", "content": call.system},
                {"role": "user", "content": user},
            ],
            "format": schema_for_output(call.schema_name),
            "stream": False,
            "options": {"temperature": 0, "num_predict": call.max_tokens},
        }

    def _complete(self, call: AICall) -> RawCompletion:
        request = self.build_request(call)
        try:
            response = self.client.post(self.chat_url, json=request)
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            logger.warning("ollama call failed: status %s", exc.response.status_code)
            raise AIUnavailable(f"Ollama error {exc.response.status_code}") from None
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("ollama unreachable: %s", type(exc).__name__)
            raise AIUnavailable("Ollama unreachable") from None

        message = body.get("message") or {}
        return RawCompletion(
            text=message.get("content"),
            model=body.get("model") or request["model"],
            tokens_in=int(body.get("prompt_eval_count") or 0),
            tokens_out=int(body.get("eval_count") or 0),
            complete=body.get("done_reason", "stop") != "length",
        )
