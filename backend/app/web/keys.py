"""API keys for ``/api/v1`` (plaintext shown once) and suggestions from other apps."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.models import User
from app.privacy.export import jsonable
from app.security import apikeys
from app.services import suggestions as svc
from app.web.deps import CACHE_NO_STORE, CACHE_PRIVATE, current_user, get_db, respond
from app.web.errors import ApiError, not_found, validation_error

router = APIRouter()

Scope = Literal[
    "profile:read",
    "contact:read",
    "resumes:write",
    "resumes:read",
    "answers:read",
    "suggestions:write",
]


class ApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    scopes: list[Scope] = Field(min_length=1)


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: float
    unit: str


class SuggestionAcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence: str = Field(min_length=1, max_length=1000)
    skills: list[str] | None = None
    metrics: list[Metric] | None = None


def _key_view(info: dict[str, Any]) -> dict[str, Any]:
    return jsonable(info)


@router.get("/keys", tags=["keys"])
def list_keys(user: User = Depends(current_user), session: Session = Depends(get_db)):
    data = [_key_view(k) for k in reversed(apikeys.list_keys(session, user.id))]
    return respond({"data": data}, 200, CACHE_PRIVATE)


@router.post("/keys", status_code=201, tags=["keys"])
def create_key(
    body: ApiKeyCreateRequest,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    if len(set(body.scopes)) != len(body.scopes):
        raise validation_error("scopes", "Each scope at most once.")
    try:
        plaintext, row = apikeys.create_key(session, user.id, body.name, list(body.scopes))
    except ValueError as exc:
        raise validation_error("body", str(exc)) from None
    session.commit()
    session.refresh(row)
    out = _key_view(apikeys.key_info(row))
    out["key"] = plaintext  # shown once; only the hash is stored
    return respond(out, 201, CACHE_NO_STORE)


@router.delete("/keys/{key_id}", tags=["keys"])
def revoke_key(key_id: str, user: User = Depends(current_user), session: Session = Depends(get_db)):
    try:
        kid = uuid.UUID(key_id)
    except ValueError:
        raise not_found() from None
    if not apikeys.revoke_key(session, user.id, kid):
        raise not_found()
    session.commit()
    return Response(status_code=204)


def _sug_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except svc.SuggestionNotFound:
        raise not_found() from None
    except svc.AlreadyDecided:
        raise ApiError(
            409, "already_decided", "This item was already accepted or rejected."
        ) from None
    except svc.SuggestionInvalid as exc:
        raise validation_error(exc.field, str(exc)) from None


@router.get("/suggestions", tags=["suggestions"])
def list_suggestions(
    status: Literal["pending", "accepted", "rejected"] = "pending",
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    data = svc.list_suggestions(session, user.id, status)
    return respond({"data": data}, 200, CACHE_PRIVATE)


@router.post("/suggestions/{suggestion_id}/accept", tags=["suggestions"])
def accept_suggestion(
    suggestion_id: str,
    body: SuggestionAcceptRequest,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    metrics = None
    if body.metrics is not None:
        metrics = [
            {"value": int(m.value) if float(m.value).is_integer() else m.value, "unit": m.unit}
            for m in body.metrics
        ]
    suggestion, fact = _sug_call(
        svc.accept,
        session,
        user.id,
        suggestion_id,
        evidence=body.evidence,
        skills=body.skills,
        metrics=metrics,
    )
    session.commit()
    return respond({"suggestion": suggestion, "fact": fact}, 200, CACHE_PRIVATE)


@router.post("/suggestions/{suggestion_id}/reject", tags=["suggestions"])
def reject_suggestion(
    suggestion_id: str, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    suggestion = _sug_call(svc.reject, session, user.id, suggestion_id)
    session.commit()
    return respond({"suggestion": suggestion, "fact": None}, 200, CACHE_PRIVATE)
