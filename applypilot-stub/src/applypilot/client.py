"""Thin HTTP client for the ProofCV API v1.

The key is sent only as a Bearer header and is never logged or included in error messages.

Response shapes are not yet pinned to ``backend/openapi.yaml`` (it did not exist when this stub was
written). Where the shape is a guess (``/facts`` envelope and pagination, where a 422 puts its
honesty report), the guess is noted next to the code.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

API_PREFIX = "/api/v1"
USER_AGENT = "applypilot-stub/0.1"
MAX_RETRY_WAIT_SECONDS = 60.0
DEFAULT_RETRY_WAIT_SECONDS = 1.0
MAX_FACT_PAGES = 50
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
RESUME_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
JOB_GONE_CODES = frozenset({"job_closed", "job_expired"})


class ProofCVError(Exception):
    """A ProofCV call failed. ``status_code`` is 0 for client-side problems."""

    def __init__(self, status_code: int, message: str, body: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class HonestyCheckFailed(ProofCVError):
    """POST /resumes returned 422 because the honesty check failed."""

    def __init__(self, honesty_report: Any, body: Any = None) -> None:
        super().__init__(422, "ProofCV refused the resume: the honesty check failed", body)
        self.honesty_report = honesty_report


class JobUnavailable(ProofCVError):
    """The JobPulse job is closed or expired (ProofCV 409/422, or JobPulse's own status)."""


def base_url_problem(base_url: str) -> str | None:
    """Return why a base URL is unsafe or unusable, or None if it is fine.

    Plain http:// would send the Bearer key in cleartext, so it is allowed only for local hosts.
    """
    base = base_url.strip()
    if not base:
        return "is empty"
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "must be an absolute http(s) URL"
    if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
        return "must use https:// (plain http:// is allowed only for localhost)"
    return None


def api_root(base_url: str) -> str:
    """Return the API v1 root for a base URL, with or without the /api/v1 suffix."""
    problem = base_url_problem(base_url)
    if problem:
        raise ValueError(f"base URL {problem}")
    base = base_url.strip().rstrip("/")
    return base if base.endswith(API_PREFIX) else base + API_PREFIX


def _json_or_none(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


def retry_after_seconds(raw: str | None, now: datetime | None = None) -> float:
    """Parse Retry-After as seconds or an HTTP date. Missing or unreadable means 1 second."""
    raw = (raw or "").strip()
    if not raw:
        return DEFAULT_RETRY_WAIT_SECONDS
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return DEFAULT_RETRY_WAIT_SECONDS
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


def _nested(body: Any) -> list[dict[str, Any]]:
    """The body and, for FastAPI's HTTPException, its ``detail`` dict."""
    if not isinstance(body, dict):
        return []
    out = [body]
    if isinstance(body.get("detail"), dict):
        out.append(body["detail"])
    return out


def _field(body: Any, key: str) -> Any:
    for layer in _nested(body):
        value = layer.get(key)
        if value is not None:
            return value
    return None


def error_code(body: Any) -> str | None:
    code = _field(body, "error")
    return code if isinstance(code, str) else None


def _detail(body: Any) -> str:
    for layer in _nested(body):
        for key in ("message", "detail", "error"):
            value = layer.get(key)
            if isinstance(value, str) and value:
                return value
    if isinstance(body, dict) and isinstance(body.get("detail"), list):
        # FastAPI request validation: [{"loc": [...], "msg": "...", ...}, ...]
        parts = []
        for err in body["detail"][:5]:
            if isinstance(err, dict):
                loc = ".".join(str(p) for p in err.get("loc") or ())
                parts.append(f"{loc}: {err.get('msg', 'invalid')}" if loc else str(err.get("msg")))
        return "; ".join(parts)
    return ""


def extract_honesty_report(body: Any) -> dict[str, Any] | None:
    """Find the honesty report in a 422 body (top level or under FastAPI's ``detail``)."""
    report = _field(body, "honesty_report")
    return report if isinstance(report, dict) else None


def resume_path(resume_id: str, suffix: str = "") -> str:
    """URL path for a resume id from the server, refusing anything that is not a plain id."""
    if not isinstance(resume_id, str) or not RESUME_ID_RE.match(resume_id):
        raise ProofCVError(0, f"ProofCV returned an unexpected resume id {resume_id!r}")
    return f"/resumes/{resume_id}{suffix}"


class ProofCVClient:
    """Calls ProofCV API v1 with one scoped key."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("a ProofCV API key is required")
        self.api_root = api_root(base_url)
        self._max_retries = max_retries
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=self.api_root,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ProofCVClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- transport -------------------------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            try:
                resp = self._http.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                raise ProofCVError(0, f"could not reach ProofCV ({type(exc).__name__})") from exc
            if resp.status_code == 429:
                raw = resp.headers.get("Retry-After")
                wait = retry_after_seconds(raw)
                if wait > MAX_RETRY_WAIT_SECONDS:
                    # The 20 new resumes/day quota answers with hours: waiting is pointless.
                    raise ProofCVError(
                        429,
                        f"{method} {path}: 429, the daily resume quota or rate limit was hit; "
                        f"ProofCV says retry after {raw or '?'}",
                        _json_or_none(resp),
                    )
                if attempt < self._max_retries:
                    attempt += 1
                    (self._sleep or time.sleep)(wait)
                    continue
            if resp.is_success:
                return resp
            raise self._error(method, path, resp)

    @staticmethod
    def _error(method: str, path: str, resp: httpx.Response) -> ProofCVError:
        body = _json_or_none(resp)
        where = f"{method} {path}"
        status = resp.status_code
        if status == 401:
            msg = f"{where}: 401, ProofCV rejected the API key (missing, invalid or revoked)"
        elif status == 403:
            required = _field(body, "required")
            msg = f"{where}: 403, the key lacks scope {required or '(unknown)'}"
        elif status == 429:
            msg = (
                f"{where}: 429, rate limited after retries (retry after "
                f"{resp.headers.get('Retry-After', '?')})"
            )
        else:
            detail = _detail(body)
            msg = f"{where}: HTTP {status}" + (f", {detail}" if detail else "")
        return ProofCVError(status, msg, body)

    # ---- endpoints -------------------------------------------------------------------------

    def get_meta(self) -> dict[str, Any]:
        return self._request("GET", "/meta").json()

    def get_profile(self) -> dict[str, Any]:
        return self._request("GET", "/profile").json()

    def list_facts(self, *, type: str | None = None, skill: str | None = None) -> list[dict]:
        """All facts, following ``next_cursor`` if the response is paginated.

        Accepted shapes until openapi.yaml pins one: a bare list, or an object with the list under
        ``facts``, ``items`` or ``data`` and an optional ``next_cursor`` (sent back as ``cursor``).
        """
        params = {k: v for k, v in (("type", type), ("skill", skill)) if v}
        facts: list[dict] = []
        seen: set[str] = set()
        for _ in range(MAX_FACT_PAGES):
            body = self._request("GET", "/facts", params=params).json()
            if isinstance(body, list):
                return facts + body
            items = None
            if isinstance(body, dict):
                items = next(
                    (body[k] for k in ("facts", "items", "data") if isinstance(body.get(k), list)),
                    None,
                )
            if items is None:
                raise ProofCVError(0, "GET /facts: unexpected response shape", body)
            facts.extend(items)
            cursor = body.get("next_cursor")
            if not cursor:
                return facts
            if not isinstance(cursor, str) or cursor in seen:
                raise ProofCVError(0, "GET /facts: pagination cursor repeated or invalid", body)
            seen.add(cursor)
            params = {**params, "cursor": cursor}
        raise ProofCVError(0, f"GET /facts: more than {MAX_FACT_PAGES} pages")

    def create_resume(
        self, *, job_id: str, audience: str, max_pages: int
    ) -> dict[str, Any]:
        payload = {"job_id": job_id, "audience": audience, "max_pages": max_pages}
        try:
            return self._request("POST", "/resumes", json=payload).json()
        except ProofCVError as exc:
            code = error_code(exc.body)
            if exc.status_code == 422:
                report = extract_honesty_report(exc.body)
                if report is not None:
                    raise HonestyCheckFailed(report, exc.body) from exc
            if exc.status_code == 409 or (exc.status_code == 422 and code in JOB_GONE_CODES):
                raise JobUnavailable(
                    exc.status_code,
                    f"ProofCV will not tailor for job {job_id}: it is closed or expired ({exc})",
                    exc.body,
                ) from exc
            # Any other 422 (e.g. FastAPI request validation) keeps its own message.
            raise

    def get_resume(self, resume_id: str) -> dict[str, Any]:
        return self._request("GET", resume_path(resume_id)).json()

    def get_resume_pdf(self, resume_id: str) -> tuple[bytes, str | None]:
        path = resume_path(resume_id, "/pdf")
        resp = self._request("GET", path, headers={"Accept": "application/pdf"})
        if not resp.content.startswith(b"%PDF"):
            raise ProofCVError(0, f"GET {path} did not return a PDF")
        return resp.content, resp.headers.get("ETag")

    def get_answers(self) -> dict[str, Any]:
        return self._request("GET", "/answers").json()

    def create_suggestion(
        self, *, fact: dict[str, Any], reason: str, from_app: str
    ) -> tuple[dict[str, Any], int]:
        """POST /suggestions; returns (body as sent back, HTTP status code)."""
        payload = {"fact": fact, "reason": reason, "from_app": from_app}
        resp = self._request("POST", "/suggestions", json=payload)
        body = _json_or_none(resp)
        return (body if isinstance(body, dict) else {}), resp.status_code
