"""Classify HTTP failures and persist optional 403 diagnostics."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from tikstractormf.models import Media, sanitize_filename


def _status_code(exc: BaseException) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    curl = None
    try:
        from tikstractormf._backend import _curl_exc

        curl = _curl_exc()
    except Exception:
        curl = None
    if curl is not None and isinstance(exc, curl.HTTPError):
        resp = getattr(exc, "response", None)
        sc = getattr(resp, "status_code", None)
        return int(sc) if sc is not None else None
    sc = getattr(exc, "status_code", None)
    return int(sc) if sc is not None else None


def _is_forbidden(exc: BaseException) -> bool:
    return _status_code(exc) == 403


def _redact_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not headers:
        return out
    sensitive = ("cookie", "set-cookie", "authorization", "x-csrf-token")
    for k, v in headers.items():
        lk = str(k).lower()
        if lk in sensitive or "token" in lk:
            out[str(k)] = "[REDACTED]"
        else:
            out[str(k)] = str(v)
    return out


def _save_403_diagnostic(
    path: Path,
    *,
    media: Media,
    url: str,
    request_headers: dict[str, str],
    response: Any = None,
    exc: BaseException | None = None,
) -> None:
    try:
        body_snippet = ""
        resp_headers: dict[str, str] = {}
        status_code: int | None = None
        if response is not None:
            status_code = getattr(response, "status_code", None)
            try:
                resp_headers = _redact_headers(dict(getattr(response, "headers", {}) or {}))
            except Exception:
                resp_headers = {}
            try:
                text = getattr(response, "text", None)
                if text is None and hasattr(response, "content"):
                    text = response.content.decode("utf-8", errors="replace")
                if text is not None:
                    body_snippet = str(text)[:1024]
            except Exception:
                body_snippet = ""
        if status_code is None and exc is not None:
            status_code = _status_code(exc)
        payload = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "media_id": media.id,
            "post_id": media.post_id,
            "url": url,
            "status_code": status_code,
            "request_headers": _redact_headers(request_headers),
            "response_headers": resp_headers,
            "response_body_snippet": body_snippet,
            "exception": repr(exc) if exc is not None else None,
        }
        path.mkdir(parents=True, exist_ok=True)
        safe_id = sanitize_filename(str(media.id), max_length=64) or "media"
        filename = f"403_{safe_id}_{uuid.uuid4().hex}.json"
        target = path / filename
        if target.parent != path:
            return
        text_out = json.dumps(payload, ensure_ascii=False, indent=2)
        # O_EXCL + mode 0600 keeps diagnostics private from creation and avoids
        # overwriting an existing file if a UUID ever repeated.
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                fd = -1
                handle.write(text_out)
        finally:
            if fd >= 0:
                os.close(fd)
    except Exception:
        pass
