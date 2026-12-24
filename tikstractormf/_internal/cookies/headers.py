"""Select site and CDN cookies without crossing cookie-domain boundaries."""

from __future__ import annotations

import http.cookiejar
from typing import Any
from urllib.parse import urlsplit

import httpx

_TIKTOK_CDN_HOST_SUFFIXES = (
    ".tiktokv.com",
    ".tiktokcdn.com",
    ".tiktokcdn-us.com",
    ".tiktokcdn-eu.com",
    ".muscdn.com",
    ".byteoversea.com",
    ".ibytedtos.com",
)
_CDN_FORWARD_COOKIE_NAMES = frozenset({"msToken", "tt_chain_token"})


def _snapshot_cookies(cookies: Any) -> list[Any]:
    """Return a stable snapshot of the jar for lock-free iteration.

    ``CookieJar.set_cookie`` takes the jar's internal ``_cookies_lock``, but
    iteration does not. While one thread rotates msToken/tt_chain_token from an
    API response, download workers may be reading the same jar; iterating the
    live object can raise ``RuntimeError: dictionary changed size during
    iteration``. Take the same lock and copy before iterating.
    """
    if not cookies:
        return []
    jar = cookies.jar if isinstance(cookies, httpx.Cookies) else cookies
    lock = getattr(jar, "_cookies_lock", None)
    if lock is None:
        return list(jar)
    with lock:
        return list(jar)


def cookie_header_for_url(
    cookies: Any,
    url: str,
    *,
    forward_tiktok_cdn_tokens: bool = False,
) -> str | None:
    """Build a Cookie header without crossing cookie-domain boundaries.

    TikTok's CDN sometimes needs its rotating signature cookies even though
    they are scoped to ``.tiktok.com``. Forward only those known tokens, and
    only to TikTok's media CDN hosts; never forward unrelated site cookies.
    """
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if not host:
        return None

    cdn_host = any(host.endswith(suffix) for suffix in _TIKTOK_CDN_HOST_SUFFIXES)
    parts: list[str] = []
    for cookie in _snapshot_cookies(cookies):
        name = getattr(cookie, "name", None)
        value = getattr(cookie, "value", None)
        domain = getattr(cookie, "domain", None)
        if not isinstance(name, str) or not name or not isinstance(value, str):
            continue
        if not isinstance(domain, str) or not domain:
            continue

        normalized_domain = domain.lstrip(".").lower().rstrip(".")
        domain_specified = bool(getattr(cookie, "domain_specified", domain.startswith(".")))
        domain_matches = host == normalized_domain or (
            domain_specified and host.endswith(f".{normalized_domain}")
        )
        cdn_token_matches = (
            forward_tiktok_cdn_tokens
            and cdn_host
            and domain_specified
            and normalized_domain == "tiktok.com"
            and name in _CDN_FORWARD_COOKIE_NAMES
        )
        if domain_matches or cdn_token_matches:
            parts.append(f"{name}={value}")

    return "; ".join(parts) or None


def get_csrf_token(cookies: http.cookiejar.CookieJar | httpx.Cookies) -> str | None:
    """Extract a CSRF-like token from cookies (TikTok uses msToken/tt_chain_token)."""
    # Prefer the most specific token first while reading a locked snapshot so a
    # concurrent rotation cannot mutate the jar during iteration.
    found: dict[str, str] = {}
    for cookie in _snapshot_cookies(cookies):
        name = getattr(cookie, "name", None)
        value = getattr(cookie, "value", None)
        if name in {"csrftoken", "msToken", "tt_chain_token", "sessionid"} and value:
            found.setdefault(name, str(value))
    for name in ("csrftoken", "msToken", "tt_chain_token", "sessionid"):
        if name in found:
            return found[name]
    return None
