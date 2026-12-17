"""The profile interview (phase 3): code picks the weakest facts, asks about action, scale and
result one question at a time, and turns the candidate's own answers into verified facts.

See :mod:`app.interview.service` for the database-backed interface and
:mod:`app.interview.engine` for the pure state machine.
"""

from app.interview.checks import check_proposal
from app.interview.errors import (
    AlreadyDecided,
    FactNotFound,
    InterviewError,
    InvalidAnswer,
    ProposalInvalid,
    ProposalNotFound,
    SessionFinished,
    SessionNotFound,
)
from app.interview.service import (
    accept_proposal,
    answer,
    get_interview,
    reject_proposal,
    start_session,
)
from app.interview.weakness import pick_weakest, weakness

__all__ = [
    "AlreadyDecided",
    "FactNotFound",
    "InterviewError",
    "InvalidAnswer",
    "ProposalInvalid",
    "ProposalNotFound",
    "SessionFinished",
    "SessionNotFound",
    "accept_proposal",
    "answer",
    "check_proposal",
    "get_interview",
    "pick_weakest",
    "reject_proposal",
    "start_session",
    "weakness",
]
