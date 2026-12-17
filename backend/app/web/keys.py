"""API keys for ``/api/v1`` (plaintext shown once) and suggestions from other apps."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.models import SuggestionStatus, User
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


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_UNIT_ALIASES = {
    "hours": ("hours", "hour", "hrs", "hr", "h"),
    "minutes": ("minutes", "minute", "mins", "min"),
    "seconds": ("seconds", "second", "secs", "sec", "s"),
    "percent": ("percent", "%"),
    "%": ("%", "percent"),
    "ms": ("ms", "milliseconds", "millisecond"),
    "x": ("x", "times"),
    "people": ("people", "engineers", "members", "persons"),
}
_UNIT_FILLER = frozenset({"per", "a", "an", "the", "each", "of", "in", "every"})
_WINDOW_WORDS = 6
_TOKEN = re.compile(r"%|[^\W\d_]+", re.UNICODE)


def _forms(word: str) -> set[str]:
    forms = {word, *_UNIT_ALIASES.get(word, ())}
    if word.endswith("s") and len(word) > 3:
        forms.add(word[:-1])
    else:
        forms.add(word + "s")
    return forms


def metric_backed(value: float, unit: str, text: str) -> bool:
    """``text`` states ``value`` with every word of ``unit`` in the few words after it.

    "20,000 refunds a day" backs ``{20000, "refunds per day"}``; "48 hrs" backs ``{48, "hours"}``;
    "40 ms" does not back ``{40, "%"}``.
    """
    unit_words = [w for w in _TOKEN.findall(unit.casefold()) if w not in _UNIT_FILLER]
    for match in _NUMBER.finditer(text):
        try:
            number = float(match.group(0).replace(",", ""))
        except ValueError:
            continue
        if round(number, 6) != round(float(value), 6):
            continue
        after = _TOKEN.findall(text[match.end() :].casefold())[:_WINDOW_WORDS]
        if all(any(f in after for f in _forms(w)) for w in unit_words):
            return True
    return False


def _check_backed_by_candidate(
    session: Session,
    user_id: uuid.UUID,
    suggestion_id: str,
    evidence: str,
    skills: list[str] | None,
    metrics: list[dict[str, Any]] | None,
) -> None:
    """Every kept skill and metric must appear in the candidate's own evidence text.

    The suggesting app's proposed fact text does not count: an app could write a skill or a
    number into its own text to back itself (CLAUDE.md rules 1 and 3). A metric must match its
    unit as well as its value. (The service layer runs its own, looser check afterwards.)
    """
    row = svc._row(session, user_id, suggestion_id, lock=False)  # noqa: SLF001
    if row.status != SuggestionStatus.PENDING:
        return  # the service answers 409
    fact = svc._suggested_fact(row)  # noqa: SLF001
    kept_skills = skills if skills is not None else list(fact.get("skills") or [])
    kept_metrics = metrics if metrics is not None else list(fact.get("metrics") or [])
    unbacked = [s for s in kept_skills if not svc._term_in(str(s), evidence)]  # noqa: SLF001
    if unbacked:
        raise validation_error(
            "skills",
            f"{len(unbacked)} skill(s) are not named in your evidence; drop them or describe "
            "them in your own words.",
        )
    bad = [
        m
        for m in kept_metrics
        if not (
            isinstance(m, dict)
            and isinstance(m.get("value"), int | float)
            and metric_backed(m["value"], str(m.get("unit") or ""), evidence)
        )
    ]
    if bad:
        raise validation_error(
            "metrics",
            f"{len(bad)} number(s) with their unit are not stated in your evidence; drop them "
            "or state them in your own words.",
        )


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
    _sug_call(
        _check_backed_by_candidate,
        session,
        user.id,
        suggestion_id,
        body.evidence.strip(),
        body.skills,
        metrics,
    )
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
