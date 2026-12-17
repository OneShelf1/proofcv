"""Errors raised by the interview service. Messages are safe to show and to log: no fact text,
no answers and no contact data ever go into them."""

from __future__ import annotations


class InterviewError(Exception):
    """Base class for interview errors."""


class SessionNotFound(InterviewError, LookupError):  # noqa: N818 - reads as "session not found"
    """No interview session with that id belongs to this user (maps to 404)."""


class SessionFinished(InterviewError):  # noqa: N818 - contract error code session_finished
    """The session is done; answers are refused (maps to 409 ``session_finished``)."""


class FactNotFound(InterviewError, LookupError):  # noqa: N818 - reads as "fact not found"
    """A requested target fact is unknown, rejected, not askable or not this user's (404)."""


class ProposalNotFound(InterviewError, LookupError):  # noqa: N818 - reads as "not found"
    """No proposal ``n`` in this session (maps to 404)."""


class AlreadyDecided(InterviewError):  # noqa: N818 - contract error code already_decided
    """The proposal was already accepted or rejected (maps to 409 ``already_decided``)."""


class InvalidAnswer(InterviewError, ValueError):  # noqa: N818 - a ValueError for 422
    """The answer is not exactly one of text / dont_know / skip, or the text is empty/too long."""


class ProposalInvalid(InterviewError, ValueError):  # noqa: N818 - a ValueError for 422
    """The proposal (or the candidate's own text for it) fails the code checks.

    ``reasons`` holds rule codes only (e.g. ``number_not_in_answers``), never text.
    """

    def __init__(self, reasons: list[str]):
        self.reasons = list(reasons)
        super().__init__("proposal fails the interview checks: " + ", ".join(self.reasons))
