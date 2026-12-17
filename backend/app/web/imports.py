"""Imports: the candidate's own resume file, LinkedIn export ZIP, public GitHub, brain dump.

Every import needs recorded consent (428 otherwise). The uploaded bytes live only in memory for
the request: only the extracted text is stored (``sources.extracted_text``). The AI-path
importers get the provider bound to the stored contact, so known contact values are redacted
before any AI call.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Fact, Source, User
from app.domain import ContactInfo
from app.importers import (
    ImportFailed,
    import_braindump,
    import_github,
    import_linkedin_zip,
    import_resume_docx,
    import_resume_pdf,
)
from app.privacy.export import contact_view, iso
from app.security.contacts import load_contact
from app.services.imports import CONTACT_NOT_SAVED_WARNING, persist_import
from app.web.deps import (
    BRAINDUMP_MAX_CHARS,
    CACHE_PRIVATE,
    LINKEDIN_ZIP_MAX_BYTES,
    RESUME_UPLOAD_MAX_BYTES,
    current_user,
    get_ai_provider,
    get_db,
    get_github_client,
    require_consent,
    respond,
)
from app.web.errors import ApiError

router = APIRouter(tags=["imports"])

PDF_TYPES = {"application/pdf"}
DOCX_TYPES = {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
ZIP_TYPES = {"application/zip", "application/x-zip-compressed", "application/octet-stream"}


class GithubImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(pattern=r"^[A-Za-z0-9](-?[A-Za-z0-9]){0,38}$")


class BraindumpImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=BRAINDUMP_MAX_CHARS)


def _too_large(limit: int) -> ApiError:
    mb = limit // (1024 * 1024)
    return ApiError(413, "file_too_large", f"The file is larger than {mb} MB.")


async def read_limited(upload: UploadFile, limit: int) -> bytes:
    """The upload's bytes, refusing more than ``limit`` (413) and an empty file (422)."""
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise _too_large(limit)
    if not data:
        raise ApiError(422, "invalid_file", "The file is empty.")
    return data


def _bound(provider: Any, contact: ContactInfo | None, session: Session, user: User) -> Any:
    bind = getattr(provider, "bind", None)
    if bind is None:
        return provider
    return bind(contact=contact, session=session, user_id=user.id)


def _mask(value: str) -> str:
    """Enough to recognise a value, not enough to read it back (the response is cacheable)."""
    value = value.strip()
    if "@" in value:  # email: first letter and domain
        local, _, domain = value.partition("@")
        return f"{local[:1]}***@{domain}"
    digits = [c for c in value if c.isdigit()]
    if len(digits) >= 7 and len(digits) >= len(value.replace(" ", "")) - 2:  # phone
        return "*" * (len(digits) - 2) + "".join(digits[-2:])
    if "/" in value or "." in value:  # link: host only
        host = value.split("://", 1)[-1].split("/", 1)[0]
        return f"{host}/***"
    return " ".join(f"{w[:1]}***" for w in value.split())


def contact_suggestion(
    found: ContactInfo | None, stored: ContactInfo | None
) -> dict[str, str] | None:
    """The contract's masked ``ContactSuggestion``: found values that differ from the stored
    record, masked. None when nothing new was found."""
    new = contact_view(found) or {}
    old = contact_view(stored) or {}
    out: dict[str, str] = {}
    for key, value in new.items():
        if not isinstance(value, str) or not value.strip():
            continue
        if str(old.get(key) or "").strip().casefold() == value.strip().casefold():
            continue
        out[key] = _mask(value)
    return out or None


def _finish(session: Session, user: User, result: Any) -> Any:
    stored = load_contact(session, user.id)
    body = persist_import(session, user.id, result)
    if CONTACT_NOT_SAVED_WARNING in body.get("warnings", []):
        result.contact_suggested = result.contact
    suggestion = contact_suggestion(getattr(result, "contact_suggested", None), stored)
    body["contact_suggested"] = suggestion
    session.commit()
    return respond(body, 201, CACHE_PRIVATE)


@router.post("/imports/resume", status_code=201)
async def import_resume(
    file: UploadFile = File(...),
    user: User = Depends(require_consent),
    session: Session = Depends(get_db),
    provider: Any = Depends(get_ai_provider),
):
    name = (file.filename or "").lower()
    ctype = (file.content_type or "").split(";")[0].strip().lower()
    is_pdf = ctype in PDF_TYPES or name.endswith(".pdf")
    is_docx = ctype in DOCX_TYPES or name.endswith(".docx")
    if not (is_pdf or is_docx):
        raise ApiError(415, "unsupported_media_type", "Upload a PDF or DOCX file.")
    data = await read_limited(file, RESUME_UPLOAD_MAX_BYTES)
    if data.startswith(b"%PDF"):
        kind = "pdf"
    elif data.startswith(b"PK"):
        kind = "docx"
    else:
        raise ApiError(415, "unsupported_media_type", "Upload a PDF or DOCX file.")
    contact = load_contact(session, user.id)
    bound = _bound(provider, contact, session, user)
    try:
        if kind == "pdf":
            result = import_resume_pdf(data, bound, contact=contact)
        else:
            result = import_resume_docx(data, bound, contact=contact)
    except ImportFailed as exc:
        raise ApiError(422, "invalid_file", str(exc)) from None
    finally:
        del data
    return _finish(session, user, result)


@router.post("/imports/linkedin", status_code=201)
async def import_linkedin(
    file: UploadFile = File(...),
    user: User = Depends(require_consent),
    session: Session = Depends(get_db),
):
    name = (file.filename or "").lower()
    ctype = (file.content_type or "").split(";")[0].strip().lower()
    if not (ctype in ZIP_TYPES or name.endswith(".zip")):
        raise ApiError(415, "unsupported_media_type", "Upload the LinkedIn data export ZIP.")
    data = await read_limited(file, LINKEDIN_ZIP_MAX_BYTES)
    if not data.startswith(b"PK"):
        raise ApiError(415, "unsupported_media_type", "Upload the LinkedIn data export ZIP.")
    try:
        result = import_linkedin_zip(data)
    except ImportFailed as exc:
        raise ApiError(422, "invalid_file", str(exc)) from None
    finally:
        del data
    return _finish(session, user, result)


@router.post("/imports/github", status_code=201)
def import_github_route(
    body: GithubImportRequest,
    user: User = Depends(require_consent),
    session: Session = Depends(get_db),
    client: Any = Depends(get_github_client),
):
    try:
        result = import_github(body.username, client=client)
    except ImportFailed as exc:
        message = str(exc)
        if "No public GitHub user" in message:
            raise ApiError(404, "github_user_not_found", message) from None
        if "not a valid GitHub username" in message:
            raise ApiError(
                422,
                "validation_error",
                "Request is invalid.",
                fields=[{"field": "username", "message": message}],
            ) from None
        raise ApiError(502, "upstream_unavailable", message) from None
    return _finish(session, user, result)


@router.post("/imports/braindump", status_code=201)
def import_braindump_route(
    body: BraindumpImportRequest,
    user: User = Depends(require_consent),
    session: Session = Depends(get_db),
    provider: Any = Depends(get_ai_provider),
):
    contact = load_contact(session, user.id)
    try:
        result = import_braindump(
            body.text, _bound(provider, contact, session, user), contact=contact
        )
    except ImportFailed as exc:
        raise ApiError(422, "invalid_file", str(exc)) from None
    return _finish(session, user, result)


@router.get("/sources")
def list_sources(user: User = Depends(current_user), session: Session = Depends(get_db)):
    sources = list(
        session.scalars(
            select(Source)
            .where(Source.user_id == user.id)
            .order_by(Source.created_at.desc(), Source.id)
        )
    )
    counts: dict[Any, int] = {}
    for sid in session.scalars(
        select(Fact.source_id).where(Fact.user_id == user.id, Fact.source_id.is_not(None))
    ):
        counts[sid] = counts.get(sid, 0) + 1
    data = [
        {
            "id": str(s.id),
            "kind": getattr(s.kind, "value", s.kind),
            "label": s.label,
            "fact_count": counts.get(s.id, 0),
            "created_at": iso(s.created_at),
        }
        for s in sources
    ]
    return respond({"data": data}, 200, CACHE_PRIVATE)
