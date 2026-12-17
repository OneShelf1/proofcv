"""The profile interview: one question at a time, proposals built only from the answers.

Accepting a proposal creates a VERIFIED fact (the candidate's acceptance is the verification)
and rejects the fact it rewrites at once. Private form answers the candidate mentions in an
answer (CTC, notice period, ...) are cut out of the transcript by the interview module; this
layer returns them as ``private_answers_suggested`` so the candidate can save them with
``PUT /app/answers``. Nothing is saved to the answers here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.models import User
from app.domain import AIOutputInvalid, AIUnavailable
from app.importers.private import find_private
from app.interview import errors as ierr
from app.interview import service as interview
from app.security.contacts import load_contact
from app.services.imports import suggested_answers
from app.web.deps import CACHE_PRIVATE, current_user, get_ai_provider, get_db, respond
from app.web.errors import ApiError, not_found, validation_error
from app.web.imports import _bound

router = APIRouter(tags=["interview"])


class InterviewStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact_ids: list[str] | None = Field(default=None, min_length=1, max_length=5)


class InterviewAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, min_length=1, max_length=5000)
    dont_know: bool | None = None
    skip: bool | None = None


class AcceptProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, min_length=1, max_length=1000)


def _errors(exc: Exception) -> ApiError:
    if isinstance(exc, ierr.SessionNotFound | ierr.ProposalNotFound):
        return not_found()
    if isinstance(exc, ierr.FactNotFound):
        return ApiError(404, "not_found", "A fact to ask about is not a verified fact of yours.")
    if isinstance(exc, ierr.SessionFinished):
        return ApiError(409, "session_finished", "This interview is finished; start a new one.")
    if isinstance(exc, ierr.AlreadyDecided):
        return ApiError(409, "already_decided", "This item was already accepted or rejected.")
    if isinstance(exc, ierr.ProposalInvalid):
        return validation_error(
            "text", "Fails the interview checks: " + ", ".join(exc.reasons), "Proposal rejected."
        )
    if isinstance(exc, AIUnavailable | AIOutputInvalid):
        return ApiError(
            502, "ai_unavailable", "The AI provider did not respond; nothing was saved."
        )
    return validation_error("body", "Invalid request.")


_HANDLED = (ierr.InterviewError, AIUnavailable, AIOutputInvalid, ValueError)


def _turn_out(turn: dict[str, Any], private: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(turn)
    target = out.get("target_fact")
    if isinstance(target, dict) and "id" in target:
        out["target_fact"] = _normalise_fact(target)
    if private:
        out["private_answers_suggested"] = private
    return out


def _normalise_fact(fact: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in fact.items() if k != "replaces_fact_id" or v is not None}
    for key in ("start_date", "end_date"):
        value = out.get(key)
        if isinstance(value, str) and len(value) != 7:
            out[key] = value[:7] if len(value) == 10 else None
    if out.get("confidence") is None:
        out["confidence"] = 0.0
    return out


def _proposal(session: Session, user: User, session_id: str, n: int) -> dict[str, Any]:
    data = interview.get_interview(session, user.id, session_id)
    for proposal in data["proposals"]:
        if proposal["n"] == n:
            return proposal
    raise not_found()


@router.post("/interview/sessions", status_code=201)
def start_interview(
    body: InterviewStartRequest | None = Body(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
    provider: Any = Depends(get_ai_provider),
):
    try:
        result = interview.start_session(
            session,
            user.id,
            _bound(provider, load_contact(session, user.id), session, user),
            fact_ids=body.fact_ids if body else None,
        )
    except _HANDLED as exc:
        session.rollback()
        raise _errors(exc) from None
    session.commit()
    return respond(
        {"session_id": result["session_id"], "turn": _turn_out(result["turn"])},
        201,
        CACHE_PRIVATE,
    )


@router.post("/interview/sessions/{session_id}/answer")
def answer_interview(
    session_id: str,
    body: InterviewAnswer,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
    provider: Any = Depends(get_ai_provider),
):
    given = [body.text is not None, body.dont_know is True, body.skip is True]
    if sum(given) != 1 or body.dont_know is False or body.skip is False:
        raise validation_error("body", "Send exactly one of text, dont_know: true or skip: true.")
    private: dict[str, Any] = {}
    if body.text:
        private = suggested_answers(find_private(body.text)[0])
    try:
        turn = interview.answer(
            session,
            user.id,
            session_id,
            text=body.text,
            dont_know=bool(body.dont_know),
            skip=bool(body.skip),
            provider=_bound(provider, load_contact(session, user.id), session, user),
        )
    except _HANDLED as exc:
        session.rollback()
        raise _errors(exc) from None
    session.commit()
    return respond(_turn_out(turn, private), 200, CACHE_PRIVATE)


@router.post("/interview/sessions/{session_id}/proposals/{n}/accept", status_code=201)
def accept_proposal(
    session_id: str,
    n: int,
    body: AcceptProposalRequest | None = Body(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    if n < 0:
        raise not_found()
    try:
        fact = interview.accept_proposal(
            session, user.id, session_id, n, text=body.text if body else None
        )
        proposal = _proposal(session, user, session_id, n)
    except _HANDLED as exc:
        session.rollback()
        raise _errors(exc) from None
    session.commit()
    return respond({"proposal": proposal, "fact": _normalise_fact(fact)}, 201, CACHE_PRIVATE)


@router.post("/interview/sessions/{session_id}/proposals/{n}/reject")
def reject_proposal(
    session_id: str,
    n: int,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    if n < 0:
        raise not_found()
    try:
        interview.reject_proposal(session, user.id, session_id, n)
        proposal = _proposal(session, user, session_id, n)
    except _HANDLED as exc:
        session.rollback()
        raise _errors(exc) from None
    session.commit()
    return respond({"proposal": proposal, "fact": None}, 200, CACHE_PRIVATE)
