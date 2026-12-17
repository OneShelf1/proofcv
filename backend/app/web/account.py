"""Export everything, delete everything (one button), app metadata."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Body, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import APP_VERSION, get_settings
from app.db.models import ProfileVersion, User
from app.privacy.delete import delete_everything
from app.privacy.export import (
    contract_raw_export,
    export_json_resume,
    export_raw,
    iso,
    profile_version,
)
from app.web.deps import (
    BRAINDUMP_MAX_CHARS,
    CACHE_NO_STORE,
    CONSENT_VERSION,
    LINKEDIN_ZIP_MAX_BYTES,
    RESUME_UPLOAD_MAX_BYTES,
    RESUMES_PER_DAY,
    current_user,
    get_db,
    respond,
)
from app.web.errors import validation_error

router = APIRouter(tags=["account"])

DELETE_PHRASE = "DELETE MY DATA"


@router.get("/export")
def export(
    format: Literal["json_resume", "raw"],  # noqa: A002 - contract query name
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    now = datetime.now(UTC)
    if format == "json_resume":
        body = export_json_resume(session, user.id, now=now)
    else:
        body = contract_raw_export(
            export_raw(session, user.id, current_consent_version=CONSENT_VERSION, now=now)
        )
        # Never-saved answers have no timestamp; like GET /app/answers, use the account's.
        if isinstance(body.get("answers"), dict) and body["answers"].get("updated_at") is None:
            body["answers"]["updated_at"] = iso(user.created_at)
    filename = f"proofcv-export-{format.replace('_', '-')}-{now.date().isoformat()}.json"
    return respond(
        body,
        200,
        {**CACHE_NO_STORE, "Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/account", status_code=204)
def delete_account(
    body: dict | None = Body(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
):
    if not isinstance(body, dict) or set(body) != {"confirm"} or body["confirm"] != DELETE_PHRASE:
        raise validation_error("confirm", f'Type exactly "{DELETE_PHRASE}".')
    user_id = user.id
    session.expunge(user)
    delete_everything(session, user_id, commit=True)
    return Response(status_code=204)


@router.get("/meta")
def meta(user: User = Depends(current_user), session: Session = Depends(get_db)):
    updated = session.scalar(
        select(func.max(ProfileVersion.created_at)).where(ProfileVersion.user_id == user.id)
    )
    return respond(
        {
            "profile_version": profile_version(session, user.id),
            "updated_at": iso(updated or user.created_at),
            "app_version": APP_VERSION,
            "ai_provider": get_settings().ai_provider,
            "consent_version": CONSENT_VERSION,
            "limits": {
                "resume_upload_max_bytes": RESUME_UPLOAD_MAX_BYTES,
                "linkedin_zip_max_bytes": LINKEDIN_ZIP_MAX_BYTES,
                "braindump_max_chars": BRAINDUMP_MAX_CHARS,
                "resumes_per_day": RESUMES_PER_DAY,
            },
        }
    )
