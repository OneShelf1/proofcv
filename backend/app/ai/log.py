"""Usage log for AI calls: one ``ai_requests`` row per provider call.

Only the purpose, provider, model, token counts and an estimated cost are stored. The function
takes no prompt, response or personal text at all, so none can end up in the row or the log.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.models import AIRequest

logger = logging.getLogger("proofcv.ai")

# USD per million tokens (input, output). Anthropic first-party list prices; Ollama is local.
PRICES_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-sonnet-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
}
_MILLION = Decimal(1_000_000)


def estimate_cost_usd(provider: str, model: str, tokens_in: int, tokens_out: int) -> Decimal:
    """Rough cost at list price (cache discounts ignored, so this errs high). Ollama is free."""
    if provider != "claude":
        return Decimal(0)
    price_in, price_out = PRICES_PER_MTOK.get(model, (Decimal(0), Decimal(0)))
    cost = (price_in * tokens_in + price_out * tokens_out) / _MILLION
    return cost.quantize(Decimal("0.000001"))


def record_ai_request(
    session: Session | None,
    *,
    purpose: str,
    provider: str,
    model: str,
    tokens_in: int,
    tokens_out: int,
    user_id: uuid.UUID | str | None = None,
) -> AIRequest | None:
    """Add an ``ai_requests`` row to ``session`` (the caller commits). No text is stored.

    With ``session=None`` (imports and tests outside a request) only a log line with the same
    non-personal fields is written. Never raises: a malformed ``user_id`` is dropped and any
    error building the row is logged (class name only).
    """
    tokens_in = max(int(tokens_in or 0), 0)
    tokens_out = max(int(tokens_out or 0), 0)
    logger.info(
        "ai_request purpose=%s provider=%s model=%s tokens_in=%d tokens_out=%d",
        purpose,
        provider,
        model,
        tokens_in,
        tokens_out,
    )
    if session is None:
        return None
    # A usage-log problem must never throw away a valid (and already billed) AI answer.
    try:
        if user_id is not None and not isinstance(user_id, uuid.UUID):
            user_id = uuid.UUID(str(user_id))
    except ValueError:
        logger.warning("ai_request user_id is not a UUID; row stored without it")
        user_id = None
    try:
        row = AIRequest(
            user_id=user_id,
            purpose=purpose[:64],
            provider=provider[:32],
            model=model[:100],
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=estimate_cost_usd(provider, model, tokens_in, tokens_out),
        )
        session.add(row)
    except Exception as exc:  # noqa: BLE001 - logging must not break the AI call
        logger.warning("ai_request row not recorded: %s", type(exc).__name__)
        return None
    return row
