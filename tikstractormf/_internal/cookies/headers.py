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
    for cookie in cookies or ():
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
    names = ("csrftoken", "msToken", "tt_chain_token", "sessionid")
    if isinstance(cookies, httpx.Cookies):
        for n in names:
            v = cookies.get(n)
            if v:
                return str(v)
        return None
    for c in cookies:
        if getattr(c, "name", None) in names:
            value = getattr(c, "value", None)
            if value:
                return str(value)
    return None
