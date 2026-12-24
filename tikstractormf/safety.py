"""Fail-closed mode for orchestrators that cannot tolerate account restrictions."""
from email.utils import parsedate_to_datetime
from math import ceil, isfinite
from time import time
from urllib.parse import urlsplit

# Cap Retry-After waits so a bogus or hostile header cannot stall the CLI.
MAX_RETRY_AFTER_SECONDS = 3600.0


def _parse_retry_after_value(raw: object, *, now: float | None = None) -> float | None:
    """Parse a Retry-After value (delay-seconds or HTTP-date).

    Missing or invalid values return ``None``; valid values are clamped to
    ``[0, MAX_RETRY_AFTER_SECONDS]`` so callers can pass the result to sleep.
    """
    text = str(raw or "").strip()
    if not text or len(text) > 64:
        return None
    try:
        seconds = float(text)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
            if parsed is None:
                return None
            current = time() if now is None else now
            seconds = ceil(parsed.timestamp() - current)
        except (ValueError, TypeError, OverflowError, OSError):
            return None
    if not isfinite(seconds):
        return None
    return min(max(0.0, seconds), MAX_RETRY_AFTER_SECONDS)


def _retry_after(response: object) -> str:
    headers = getattr(response, "headers", {})
    raw = headers.get("retry-after") or headers.get("Retry-After") or ""
    seconds = _parse_retry_after_value(raw)
    if seconds is None:
        return ""
    return f"; Retry-After: {seconds:g}"


class SiteRestriction(BaseException):
    """Bypass best-effort ``except Exception`` fallbacks after a site block."""


def check_response(response: object, *, media: bool = False) -> None:
    """Surface restrictions before the caller can retry or use another URL."""
    status = getattr(response, "status_code", None)
    if status in (301, 302, 303, 307, 308):
        location = getattr(response, "headers", {}).get("location", "")
        path = urlsplit(str(location)).path.lower().strip("/").split("/")
        if any(segment in {"login", "challenge", "checkpoint", "captcha"} for segment in path):
            raise SiteRestriction(f"challenge_required: site redirect{_retry_after(response)}")
    if status in (401, 403, 429) or (status == 503 and _retry_after(response)):
        raise SiteRestriction(f"HTTP Error {status}: site restriction{_retry_after(response)}")
    content_type = str(getattr(response, "headers", {}).get("content-type", "")).lower()
    if "text/html" in content_type or "application/json" in content_type:
        if media and status == 200:
            raise SiteRestriction("challenge_required: unexpected non-media response")
        if media:
            return
        body = str(getattr(response, "text", ""))[:200_000].lower()
        if any(marker in body for marker in (
            'id="cs"', "challenge_required", "checkpoint_required",
            "login_required", "verify your account", "confirm your identity",
        )):
            raise SiteRestriction("challenge_required: site restriction")
