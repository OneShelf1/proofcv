"""Contact details, encrypted field by field. Never sent to an AI provider, never logged.

``save_contact`` replaces the whole record (a ``None`` field is cleared) and bumps
``contact_version`` whenever the stored values change; the PDF and profile ETags use it.

This is the *profile* contact (header of the PDF, ``contact`` in ``GET /profile``). The login
email is stored apart in ``users.email_enc`` (``app.security.auth.login_email``), so clearing
or changing the email here never loses the account's login address.
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy.orm import Session

from app.db.models import Contact
from app.domain import ContactInfo
from app.security.crypto import decrypt_str, encrypt_str

_TEXT_FIELDS = ("name", "email", "phone", "city")


def _enc(value: str | None) -> bytes | None:
    if value is None:
        return None
    value = value.strip()
    return encrypt_str(value) if value else None


def _dec(token: bytes | None) -> str | None:
    return None if token is None else decrypt_str(token)


def _clean(contact: ContactInfo) -> ContactInfo:
    def text(value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("contact fields must be strings")
        return value.strip() or None

    links = contact.links or ()
    if isinstance(links, str) or not all(isinstance(link, str) for link in links):
        raise ValueError("contact links must be a list of strings")
    return ContactInfo(
        name=text(contact.name),
        email=text(contact.email),
        phone=text(contact.phone),
        city=text(contact.city),
        links=tuple(link.strip() for link in links if link and link.strip()),
    )


def _decode(row: Contact) -> ContactInfo:
    links_json = _dec(row.links_enc)
    links = tuple(json.loads(links_json)) if links_json else ()
    return ContactInfo(
        name=_dec(row.name_enc),
        email=_dec(row.email_enc),
        phone=_dec(row.phone_enc),
        city=_dec(row.city_enc),
        links=links,
    )


def load_contact(session: Session, user_id: uuid.UUID) -> ContactInfo | None:
    row = session.get(Contact, user_id)
    return None if row is None else _decode(row)


def contact_version(session: Session, user_id: uuid.UUID) -> int | None:
    row = session.get(Contact, user_id)
    return None if row is None else row.contact_version


def save_contact(session: Session, user_id: uuid.UUID, contact: ContactInfo) -> Contact:
    """Encrypt and store every field (replacing the record). Flushes; the caller commits."""
    contact = _clean(contact)
    row = session.get(Contact, user_id)
    if row is None:
        row = Contact(user_id=user_id, contact_version=1)
        session.add(row)
    elif _decode(row) != contact:
        row.contact_version = (row.contact_version or 0) + 1
    else:
        return row  # unchanged: keep the version (and the ETags) stable

    for field in _TEXT_FIELDS:
        setattr(row, f"{field}_enc", _enc(getattr(contact, field)))
    row.links_enc = encrypt_str(json.dumps(list(contact.links))) if contact.links else None
    session.flush()
    return row
