"""Security: encryption at rest, passwords and sessions, contact details and form answers,
scoped API keys, FastAPI auth dependencies and rate limits.

Submodules: crypto, passwords, auth, contacts, answers, apikeys, scopes, deps, ratelimit.
"""

from app.security.scopes import ALL_SCOPES

__all__ = ["ALL_SCOPES"]
