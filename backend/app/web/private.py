"""Contact details and private form answers. Both ``no-store``; never facts, never to AI."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.models import Contact, User
from app.domain import ContactInfo
from app.privacy.export import contact_view, iso
from app.security.answers import load_answers, save_answers
from app.security.contacts import load_contact, save_contact
from app.web.deps import CACHE_NO_STORE, current_user, get_db, respond
from app.web.errors import validation_error

router = APIRouter(tags=["private"])


class ContactBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=200)
    city: str | None = Field(max_length=100)
    phone: str | None = Field(max_length=40)
    email: str | None = Field(max_length=254)
    linkedin_url: str | None = Field(max_length=500)
    github_url: str | None = Field(max_length=500)
    portfolio_url: str | None = Field(max_length=500)


class AnswersUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notice_period_days: int | None = Field(ge=0, le=180)
    current_ctc_lpa: float | None = Field(ge=0)
    expected_ctc_lpa: float | None = Field(ge=0)
    preferred_cities: list[str]
    relocation: bool | None
    work_authorization: (
        Literal["indian_citizen", "oci_card_holder", "requires_sponsorship", "other"] | None
    )


def contact_record(session: Session, user: User) -> dict[str, Any]:
    contact = load_contact(session, user.id)
    row = session.get(Contact, user.id)
    return {
        "contact": contact_view(contact),
        "updated_at": iso(row.updated_at) if row is not None else None,
    }


def answers_view(session: Session, user: User) -> dict[str, Any]:
    answers = load_answers(session, user.id)
    if answers is None:
        return {
            "notice_period_days": None,
            "current_ctc_lpa": None,
            "expected_ctc_lpa": None,
            "preferred_cities": [],
            "relocation": None,
            "work_authorization": None,
            "updated_at": iso(user.created_at),
        }
    return {**answers, "updated_at": iso(answers["updated_at"])}


@router.get("/contact")
def get_contact(user: User = Depends(current_user), session: Session = Depends(get_db)):
    return respond(contact_record(session, user), 200, CACHE_NO_STORE)


@router.put("/contact")
def put_contact(
    body: ContactBody, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    for name in ("linkedin_url", "github_url", "portfolio_url"):
        value = getattr(body, name)
        if value is not None and not value.lower().startswith(("https://", "http://")):
            raise validation_error(name, "Use a full URL starting with https://.")
    links = tuple(
        v for v in (body.linkedin_url, body.github_url, body.portfolio_url) if v is not None
    )
    save_contact(
        session,
        user.id,
        ContactInfo(
            name=body.name or None,
            email=body.email,
            phone=body.phone,
            city=body.city,
            links=links,
        ),
    )
    session.commit()
    session.expire_all()
    return respond(contact_record(session, user), 200, CACHE_NO_STORE)


@router.get("/answers")
def get_answers(user: User = Depends(current_user), session: Session = Depends(get_db)):
    return respond(answers_view(session, user), 200, CACHE_NO_STORE)


@router.put("/answers")
def put_answers(
    body: AnswersUpdate, user: User = Depends(current_user), session: Session = Depends(get_db)
):
    try:
        save_answers(session, user.id, body.model_dump())
    except ValueError as exc:
        raise validation_error("body", str(exc)) from None
    session.commit()
    return respond(answers_view(session, user), 200, CACHE_NO_STORE)
