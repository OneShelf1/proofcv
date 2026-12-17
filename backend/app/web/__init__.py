"""The private web-app API under ``/app`` (``contracts/app-openapi.yaml``)."""

from __future__ import annotations

from fastapi import APIRouter

from app.web import account, auth, facts, imports, interview, keys, private, resumes
from app.web.errors import install_error_handlers
from app.web.limits import UploadLimitMiddleware

router = APIRouter(prefix="/app")
for _module in (auth, imports, facts, private, interview, resumes, keys, account):
    router.include_router(_module.router)

__all__ = ["UploadLimitMiddleware", "install_error_handlers", "router"]
