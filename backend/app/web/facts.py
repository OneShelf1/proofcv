"""Fact review: list, add by hand, edit, verify, reject, restore."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.models import User
from app.privacy.export import profile_version
from app.services import facts as svc
from app.web.deps import CACHE_PRIVATE, current_user, get_db, respond
from app.web.errors import ApiError, not_found, validation_error

router = APIRouter(tags=["facts"])

FactTypeName = Literal[
    "role", "bullet", "skill", "education", "project", "certification", "award", "language"
]
YM_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: float
    unit: str


class FactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: FactTypeName
    text: str = Field(min_length=1, max_length=1000)
    organization: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    start_date: str | None = Field(default=None, pattern=YM_PATTERN)
    end_date: str | None = Field(default=None, pattern=YM_PATTERN)
    metrics: list[Metric] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    visibility: Literal["resume", "private"] = "resume"
    evidence_quote: str | None = Field(default=None, min_length=1, max_length=1000)


class FactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: FactTypeName | None = None
    text: str | None = Field(default=None, min_length=1, max_length=1000)
    organization: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    start_date: str | None = Field(default=None, pattern=YM_PATTERN)
    end_date: str | None = Field(default=None, pattern=YM_PATTERN)
    metrics: list[Metric] | None = None
    skills: list[str] | None = None
    visibility: Literal["resume", "private"] | None = None


def _metric_dump(metrics: list[Metric]) -> list[dict]:
    out = []
    for m in metrics:
        value = int(m.value) if float(m.value).is_integer() else m.value
        out.append({"value": value, "unit": m.unit})
    return out


def _skills_ok(skills: list[str] | None) -> None:
    for skill in skills or []:
        if not 1 <= len(skill.strip()) <= 100:
            raise validation_error("skills", "Each skill is 1 to 100 characters.")


def _call(fn, *args):
    try:
        return fn(*args)
    except svc.FactNotFound:
        raise not_found() from None
    except svc.InvalidTransition as exc:
        raise ApiError(409, "invalid_transition", str(exc)) from None
    except svc.FactInvalid as exc:
        raise validation_error(exc.field, str(exc)) from None


@router.get("/facts")
def list_facts(
    status: Literal["unverified", "verified", "rejected"] | None = None,
    type: FactTypeName | None = None,  # noqa: A002 - contract query name
    q: str | None = Query(default=None, min_length=1, max_length=200),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    data = svc.list_facts(session, user.id, status=status, type=type, q=q)
    return respond(
        {"profile_version": profile_version(session, user.id), "data": data}, 200, CACHE_PRIVATE
    )


@router.post("/facts", status_code=201)
def create_fact(
    body: FactCreate, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    _skills_ok(body.skills)
    data = body.model_dump()
    data["metrics"] = _metric_dump(body.metrics)
    out = _call(svc.create_fact, session, user.id, data)
    session.commit()
    return respond(out, 201, CACHE_PRIVATE)


@router.patch("/facts/{fact_id}")
def update_fact(
    fact_id: str,
    body: FactUpdate,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise validation_error("body", "Give at least one field to change.")
    for key in ("type", "text", "metrics", "skills", "visibility"):
        if key in changes and changes[key] is None:
            raise validation_error(key, "Cannot be null.")
    if "metrics" in changes:
        changes["metrics"] = _metric_dump(body.metrics or [])
    _skills_ok(changes.get("skills"))
    out = _call(svc.update_fact, session, user.id, fact_id, changes)
    session.commit()
    return respond(out, 200, CACHE_PRIVATE)


@router.post("/facts/{fact_id}/verify")
def verify_fact(
    fact_id: str, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    out = _call(svc.verify_fact, session, user.id, fact_id)
    session.commit()
    return respond(out, 200, CACHE_PRIVATE)


@router.post("/facts/{fact_id}/reject")
def reject_fact(
    fact_id: str, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    out = _call(svc.reject_fact, session, user.id, fact_id)
    session.commit()
    return respond(out, 200, CACHE_PRIVATE)


@router.post("/facts/{fact_id}/restore")
def restore_fact(
    fact_id: str, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    out = _call(svc.restore_fact, session, user.id, fact_id)
    session.commit()
    return respond(out, 200, CACHE_PRIVATE)
