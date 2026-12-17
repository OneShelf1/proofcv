"""Private application-form answers (notice period, CTC...). Encrypted; never on a resume.

Each field is stored as its JSON value encrypted with Fernet, including ``null``. Before
encryption the JSON is padded with spaces to a fixed size per field (64 bytes for the scalar
fields, 2048 for ``preferred_cities``), so every ciphertext of a column has the same length
and the row does not reveal which questions were answered, which work-authorization value was
picked, or how many cities were listed. ``load_answers`` returns the contract's ``Answers``
shape (openapi.yaml), with ``updated_at`` as a datetime.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import FormAnswers
from app.security.crypto import decrypt_str, encrypt_str

WORK_AUTHORIZATION_VALUES = ("indian_citizen", "oci_card_holder", "requires_sponsorship", "other")
MAX_NOTICE_PERIOD_DAYS = 180
MAX_CTC_LPA = 100_000.0  # far above any real CTC; keeps the JSON inside the padding bucket
MAX_CITIES = 10
MAX_CITY_LENGTH = 50  # 10 x 50 four-byte chars still fits CITIES_PAD_BYTES
# Padded plaintext size per field, in bytes (see module docstring).
SCALAR_PAD_BYTES = 64
CITIES_PAD_BYTES = 2048

# Answers key -> FormAnswers column.
FIELDS: dict[str, str] = {
    "notice_period_days": "notice_period_enc",
    "current_ctc_lpa": "current_ctc_lpa_enc",
    "expected_ctc_lpa": "expected_ctc_lpa_enc",
    "preferred_cities": "preferred_cities_enc",
    "relocation": "relocation_enc",
    "work_authorization": "work_authorization_enc",
}


def empty_answers() -> dict[str, Any]:
    return {
        "notice_period_days": None,
        "current_ctc_lpa": None,
        "expected_ctc_lpa": None,
        "preferred_cities": [],
        "relocation": None,
        "work_authorization": None,
    }


def _ctc(name: str, value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a number of lakh per annum or null")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ValueError(f"{name} is out of range") from None
    if not math.isfinite(number) or not 0 <= number <= MAX_CTC_LPA:
        raise ValueError(f"{name} must be a number from 0 to {MAX_CTC_LPA:g}")
    return number


def _cities(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list | tuple):
        raise ValueError("preferred_cities must be a list of city names")
    seen: list[str] = []
    for city in value:
        if not isinstance(city, str):
            raise ValueError("preferred_cities must be a list of city names")
        city = city.strip()
        if len(city) > MAX_CITY_LENGTH or any(not ch.isprintable() for ch in city):
            raise ValueError(f"each city must be at most {MAX_CITY_LENGTH} printable characters")
        if city and city not in seen:
            seen.append(city)
    if len(seen) > MAX_CITIES:
        raise ValueError(f"at most {MAX_CITIES} preferred cities")
    return seen


def _pad(key: str, value: Any) -> str:
    """JSON for ``value`` padded with trailing spaces to the field's fixed size."""
    size = CITIES_PAD_BYTES if key == "preferred_cities" else SCALAR_PAD_BYTES
    encoded = json.dumps(value, ensure_ascii=False)
    length = len(encoded.encode("utf-8"))
    if length > size:  # validation keeps every value inside its bucket
        raise ValueError(f"{key} is too long")
    return encoded + " " * (size - length)


def validate_answers(answers: Mapping[str, Any]) -> dict[str, Any]:
    """Return a clean copy in the Answers shape; ValueError for unknown keys or bad values.

    Keys left out are stored as unanswered (``null``, or ``[]`` for preferred_cities).
    """
    if not isinstance(answers, Mapping):
        raise ValueError("answers must be an object")
    unknown = set(answers) - set(FIELDS) - {"updated_at"}
    if unknown:
        raise ValueError(f"unknown answer fields: {sorted(unknown)}")
    clean = empty_answers()

    notice = answers.get("notice_period_days")
    if notice is not None:
        if isinstance(notice, bool) or not isinstance(notice, int):
            raise ValueError("notice_period_days must be a whole number of days or null")
        if not 0 <= notice <= MAX_NOTICE_PERIOD_DAYS:
            raise ValueError(f"notice_period_days must be 0 to {MAX_NOTICE_PERIOD_DAYS}")
    clean["notice_period_days"] = notice

    clean["current_ctc_lpa"] = _ctc("current_ctc_lpa", answers.get("current_ctc_lpa"))
    clean["expected_ctc_lpa"] = _ctc("expected_ctc_lpa", answers.get("expected_ctc_lpa"))

    clean["preferred_cities"] = _cities(answers.get("preferred_cities"))

    relocation = answers.get("relocation")
    if relocation is not None and not isinstance(relocation, bool):
        raise ValueError("relocation must be true, false or null")
    clean["relocation"] = relocation

    auth = answers.get("work_authorization")
    if auth is not None and (not isinstance(auth, str) or auth not in WORK_AUTHORIZATION_VALUES):
        raise ValueError(f"work_authorization must be one of {WORK_AUTHORIZATION_VALUES} or null")
    clean["work_authorization"] = auth
    return clean


def load_answers(session: Session, user_id: uuid.UUID) -> dict[str, Any] | None:
    """The decrypted answers (Answers shape plus ``updated_at``), or None if never saved."""
    row = session.get(FormAnswers, user_id)
    if row is None:
        return None
    result = empty_answers()
    for key, column in FIELDS.items():
        token = getattr(row, column)
        if token is not None:
            value = json.loads(decrypt_str(token))
            result[key] = [] if key == "preferred_cities" and value is None else value
    result["updated_at"] = row.updated_at
    return result


def save_answers(
    session: Session, user_id: uuid.UUID, answers: Mapping[str, Any]
) -> dict[str, Any]:
    """Validate, encrypt and store (replacing the record). Flushes; the caller commits."""
    clean = validate_answers(answers)
    row = session.get(FormAnswers, user_id)
    if row is None:
        row = FormAnswers(user_id=user_id)
        session.add(row)
    else:
        row.updated_at = func.now()
    for key, column in FIELDS.items():
        setattr(row, column, encrypt_str(_pad(key, clean[key])))
    session.flush()
    session.refresh(row, ["updated_at"])
    clean["updated_at"] = row.updated_at
    return clean
