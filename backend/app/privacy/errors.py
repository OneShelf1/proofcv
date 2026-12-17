"""Errors raised by the privacy module. Messages never hold personal data."""

from __future__ import annotations


class UserNotFound(LookupError):  # noqa: N818 - reads as "the user was not found"
    """No account with this id (already deleted, or never existed)."""


class DeletionIncomplete(RuntimeError):  # noqa: N818 - reads as "the deletion was incomplete"
    """Rows for the user remain after the delete. ``remaining`` maps table -> row count."""

    def __init__(self, remaining: dict[str, int]) -> None:
        self.remaining = dict(remaining)
        tables = ", ".join(f"{name}={count}" for name, count in sorted(remaining.items()))
        super().__init__(f"rows remain after delete: {tables}")
