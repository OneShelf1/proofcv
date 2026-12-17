"""Request-size limits, enforced before the body is read into memory.

Uploads may be at most 5 MB (resume PDF/DOCX) or 10 MB (LinkedIn ZIP), plus a small allowance
for the multipart envelope; every other ``/app`` body at most 256 KB. A request that declares a
larger ``Content-Length`` is refused at once; a chunked one is counted while it streams.
"""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.web.deps import LINKEDIN_ZIP_MAX_BYTES, RESUME_UPLOAD_MAX_BYTES

MULTIPART_OVERHEAD = 64 * 1024
DEFAULT_MAX_BODY = 256 * 1024
_LIMITS = {
    "/app/imports/resume": (RESUME_UPLOAD_MAX_BYTES, "5 MB"),
    "/app/imports/linkedin": (LINKEDIN_ZIP_MAX_BYTES, "10 MB"),
}


def body_limit(path: str) -> tuple[int, str]:
    if path in _LIMITS:
        size, label = _LIMITS[path]
        return size + MULTIPART_OVERHEAD, label
    return DEFAULT_MAX_BODY, "256 KB"


class _TooLargeError(BaseException):
    """BaseException so FastAPI's body parser (which catches Exception and answers 400)
    cannot swallow it; the middleware turns it into 413 file_too_large."""


class UploadLimitMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/app"):
            await self.app(scope, receive, send)
            return
        limit, label = body_limit(scope["path"])
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    if int(value) > limit:
                        await _reject(send, label)
                        return
                except ValueError:
                    pass
        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _TooLargeError
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _TooLargeError:
            if not started:
                await _reject(send, label)
        except BaseExceptionGroup as group:  # anyio task groups may wrap it
            rest = group.subgroup(lambda e: not isinstance(e, _TooLargeError))
            if rest is not None:
                raise
            if not started:
                await _reject(send, label)


async def _reject(send: Send, label: str) -> None:
    body = json.dumps(
        {"error": "file_too_large", "message": f"The request is larger than {label}."}
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
