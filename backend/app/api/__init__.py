"""The public API (``openapi.yaml``), mounted under ``/api/v1``."""

from __future__ import annotations

from app.api.v1 import router

__all__ = ["router"]
