"""Classify HTTP failures and persist optional 403 diagnostics."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx

from tikstractormf.models import Media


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
        filename = f"403_{media.id}_{int(time.time() * 1000)}.json"
        text_out = json.dumps(payload, ensure_ascii=False, indent=2)
        (path / filename).write_text(text_out, encoding="utf-8")
    except Exception:
        pass
