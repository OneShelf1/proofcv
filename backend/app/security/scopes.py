"""API key scopes (openapi.yaml, ``x-required-scopes``)."""

from __future__ import annotations

PROFILE_READ = "profile:read"
CONTACT_READ = "contact:read"
RESUMES_READ = "resumes:read"
RESUMES_WRITE = "resumes:write"
ANSWERS_READ = "answers:read"
SUGGESTIONS_WRITE = "suggestions:write"

ALL_SCOPES: tuple[str, ...] = (
    PROFILE_READ,
    CONTACT_READ,
    RESUMES_READ,
    RESUMES_WRITE,
    ANSWERS_READ,
    SUGGESTIONS_WRITE,
)


def normalise_scopes(scopes: object) -> list[str]:
    """Deduplicate and order scopes; raise ValueError for anything not in ALL_SCOPES."""
    if isinstance(scopes, str) or not hasattr(scopes, "__iter__"):
        raise ValueError("scopes must be a list of scope names")
    wanted = set()
    for scope in scopes:  # type: ignore[union-attr]
        if scope not in ALL_SCOPES:
            raise ValueError(f"unknown scope: {scope!r}")
        wanted.add(scope)
    return [s for s in ALL_SCOPES if s in wanted]


def missing_scope(granted: object, required: tuple[str, ...] | list[str]) -> str | None:
    """The first required scope not in ``granted``, or None when all are granted."""
    granted_set = set(granted or ())  # type: ignore[arg-type]
    for scope in required:
        if scope not in granted_set:
            return scope
    return None
