"""AI provider layer: Claude, Ollama or none, behind one interface.

``get_provider()`` returns the provider named by ``AI_PROVIDER``. Every call redacts contact
data, logs usage without text, and validates the answer against the contract schema.
"""

from app.ai.base import AIProvider, get_provider
from app.domain import AIOutputInvalid, AIUnavailable

__all__ = ["AIOutputInvalid", "AIProvider", "AIUnavailable", "get_provider"]
