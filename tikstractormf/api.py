"""TikTok client — HTTP-based scraping of public profiles and posts."""

from __future__ import annotations

import http.cookiejar
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from tikstractormf._backend import (
    CurlClient,
    is_transient_error,
)
from tikstractormf._internal.scraping.post_page import fetch_post_from_page
from tikstractormf._internal.scraping.posts import build_item_list_url
from tikstractormf._internal.scraping.posts import iter_posts as _iter_posts
from tikstractormf._internal.scraping.profile import _decoy_headers as _decoy_headers
from tikstractormf._internal.scraping.profile import (
    extract_author_id,
    extract_sec_uid,
    profile_html,
)
from tikstractormf._internal.scraping.profile import get_profile as _get_profile
from tikstractormf._internal.scraping.reports import ScrapeReport as ScrapeReport
from tikstractormf._internal.scraping.reports import _finish_report as _finish_report
from tikstractormf._internal.scraping.reports import _warn as _warn
from tikstractormf._internal.scraping.stories import build_story_list_url
from tikstractormf._internal.scraping.stories import iter_stories as _iter_stories
from tikstractormf.auth import cookie_header_for_url
from tikstractormf.models import Post, Profile
from tikstractormf.rate_limit import (
    ApiRateLimiter,
    RateLimitConfig,
    backoff_sleep,
    parse_retry_after,
)


class TiktokAPI:
    def __init__(
        self,
        cookies: httpx.Cookies | Any | str | Path,
        *,
        impersonate: str | None = None,
        timeout: float = 15.0,
        rate_limit_config: RateLimitConfig | None = None,
        extract_audio: bool = False,
        verbose: bool = False,
        stop_on_restriction: bool = False,
    ):
        if isinstance(cookies, (str, Path)):
            from tikstractormf.auth import load_netscape_cookies
            cookies = load_netscape_cookies(cookies)
        self.cookies = cookies
        self.impersonate = impersonate
        self.timeout = timeout
        self._client: Any = None
        self._client_lock = threading.Lock()
        self._owns_client = False
        self.rate_limit_config = rate_limit_config or RateLimitConfig()
        self.stop_on_restriction = stop_on_restriction
        self.extract_audio = extract_audio
        self.verbose = verbose
        self._api_limiter = ApiRateLimiter(
            rps=self.rate_limit_config.rps, enabled=self.rate_limit_config.enabled
        )
        self._profile_cache: dict[str, str] = {}
        self._sec_uid_cache: dict[str, str | None] = {}
        self._item_by_id: dict[str, dict[str, Any]] = {}
        self.last_report = ScrapeReport()
        # Reused across creator/item_list pages, like gallery-dl's pagination.
        import random as _random
        self._device_id = str(_random.randint(
            7_250_000_000_000_000_000, 7_325_099_899_999_994_577))

    def _solve_challenge(self, html: str) -> bool:
        """Port of gallery-dl's _solve_challenge. Returns True on success."""
        if 'id="cs"' not in html:
            return False
        try:
            import base64
            import hashlib
            import json as _json
            import time as _time

            def _extr(s: str, start: str, end: str) -> str:
                i = s.find(start)
                if i < 0:
                    return ""
                i += len(start)
                j = s.find(end, i)
                if j < 0:
                    return ""
                return s[i:j]

            cs = _extr(_extr(html, 'id="cs"', ">"), 'class="', '"')
            if not cs:
                return False
            c = _json.loads(base64.b64decode((cs + "==").encode()).decode())
            expected = base64.b64decode((c["v"]["c"] + "==").encode())
            base = hashlib.sha256(base64.b64decode((c["v"]["a"] + "==").encode()))
            idx = 0
            import time as _t
            _deadline = _t.monotonic() + 5.0
            for i in range(1_000_000):
                if i % 50000 == 0 and _t.monotonic() > _deadline:
                    return False
                test = base.copy()
                test.update(str(i).encode())
                if test.digest() == expected:
                    idx = i
                    break
            else:
                return False

            wci = _extr(_extr(html, 'id="wci"', ">"), 'class="', '"')
            rci = _extr(_extr(html, 'id="rci"', ">"), 'class="', '"')
            rs = _extr(_extr(html, 'id="rs"', ">"), 'class="', '"')

            domain = ".tiktok.com"
            expires = int(_time.time()) + 5
            # gallery-dl: b64rencode = binascii.b2a_base64 (standard, with padding)
            c["d"] = base64.b64encode(str(idx).encode()).decode()
            v = base64.b64encode(_json.dumps(c).encode()).decode()

            self._set_challenge_cookie(wci, v, domain, expires)
            if rs and rci:
                self._set_challenge_cookie(rci, rs, domain, expires)
            return True
        except Exception:
            return False

    def _capture_rotated_cookies(self, resp: Any) -> None:
        """TikTok rotates msToken/tt_chain_token on item_list responses; the CDN
        signature is bound to that fresh value. Capture them into self.cookies so
        downloads use the same session as gallery-dl."""
        try:
            rc = getattr(resp, "cookies", None)
            if not rc:
                return
            items = list(rc.items()) if hasattr(rc, "items") else list(rc)
            for name, value in items:
                self._set_challenge_cookie(
                    str(name), str(value), ".tiktok.com", None
                )
        except Exception:
            pass

    def _set_challenge_cookie(
        self, name: str, value: str, domain: str, expires: int | None
    ) -> None:
        cookies = self.cookies
        jar_setter = None
        if isinstance(cookies, http.cookiejar.CookieJar):
            jar_setter = cookies.set_cookie
        elif not isinstance(cookies, httpx.Cookies):
            jar_setter = getattr(cookies, "set_cookie", None)
        if callable(jar_setter):
            ck = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=domain.startswith("."),
                path="/",
                path_specified=True,
                secure=True,
                expires=expires,
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
            )
            try:
                jar_setter(ck)
            except Exception:
                pass
        elif isinstance(cookies, httpx.Cookies):
            try:
                cookies.set(name, value, domain=domain)
            except Exception:
                pass
        else:
            # Keep support for cookie containers supplied by integrations.
            setter = getattr(cookies, "set", None)
            if callable(setter):
                try:
                    setter(name, value, domain=domain)
                except Exception:
                    pass

    def _get_client(self) -> Any:
        with self._client_lock:
            if self._client:
                return self._client
            if self.impersonate:
                self._client = CurlClient(
                    impersonate=self.impersonate,
                    cookies=None,
                    connect_timeout=5.0,
                    total_timeout=max(30.0, self.timeout * 2),
                )
            else:
                site_timeout = httpx.Timeout(
                    connect=5.0, read=self.timeout, write=10.0, pool=5.0
                )
                self._client = httpx.Client(
                    cookies=None,
                    timeout=site_timeout,
                    follow_redirects=True,
                    http2=True,
                )
            self._owns_client = True
            return self._client

    def _request_with_rate_limit(self, method: str, url: str, *,
                                 rate_limit: bool = True, **kwargs) -> Any:
        client = self._get_client()
        if self.stop_on_restriction:
            flag = "allow_redirects" if isinstance(client, CurlClient) else "follow_redirects"
            kwargs[flag] = False
        if rate_limit and self.rate_limit_config.enabled:
            self._api_limiter.wait()
        max_retries = 0 if self.stop_on_restriction else self.rate_limit_config.max_retries
        base = self.rate_limit_config.backoff_base
        last_exc: BaseException | None = None
        for attempt in range(max_retries + 1):
            try:
                request_kwargs = dict(kwargs)
                headers = dict(request_kwargs.pop("headers", {}) or {})
                for header_name in list(headers):
                    if header_name.lower() == "cookie":
                        headers.pop(header_name)
                cookie_header = cookie_header_for_url(self.cookies, url)
                if cookie_header:
                    headers["Cookie"] = cookie_header
                request_kwargs["headers"] = headers
                resp = client.request(method, url, **request_kwargs)
            except Exception as exc:
                if attempt < max_retries and is_transient_error(exc):
                    last_exc = exc
                    backoff_sleep(attempt, base=base)
                    continue
                raise
            if self.stop_on_restriction:
                from tikstractormf.safety import check_response

                check_response(resp)
            from tikstractormf._backend import is_retryable_status
            if is_retryable_status(resp.status_code):
                if resp.status_code == 429:
                    self._api_limiter.penalize()
                if attempt < max_retries:
                    retry_after = parse_retry_after(dict(resp.headers))
                    if retry_after is not None:
                        time.sleep(retry_after)
                    else:
                        backoff_sleep(attempt, base=base)
                    continue
                resp.raise_for_status()
                return resp
            self._capture_rotated_cookies(resp)
            resp.raise_for_status()
            self._api_limiter.relax()
            return resp
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("request failed without an exception")

    def _profile_html(self, username: str) -> str | None:
        return profile_html(self, username)

    def get_profile(self, username: str) -> Profile:
        return _get_profile(self, username)

    def _fetch_post_from_page(
        self, username: str, post_id: str, item: dict[str, Any] | None = None,
        kind: str = "video",
    ) -> Post | None:
        return fetch_post_from_page(self, username, post_id, item=item, kind=kind)

    def get_post(self, username: str, post_id: str, *, kind: str = "video") -> Post | None:
        """Fetch one publication without walking the creator's item_list."""
        username = username.lstrip("@").split("/")[0]
        if kind not in {"video", "photo"}:
            raise ValueError(f"unsupported publication kind: {kind}")
        return self._fetch_post_from_page(username, post_id, kind=kind)

    def _extract_sec_uid(self, username: str) -> str | None:
        return extract_sec_uid(self, username)

    def _build_item_list_url(self, secuid: str, cursor: int) -> str:
        return build_item_list_url(secuid, cursor, self._device_id)

    def iter_posts(
        self, username: str, *, limit: int | None = None, exclude_reposts: bool = True,
        concurrency: int = 4,
    ):
        return _iter_posts(
            self, username, limit=limit, exclude_reposts=exclude_reposts,
            concurrency=concurrency,
        )

    def get_posts(
        self, username: str, *, limit: int | None = None, exclude_reposts: bool = True,
        concurrency: int = 4,
    ) -> list[Post]:
        return list(
            self.iter_posts(
                username, limit=limit, exclude_reposts=exclude_reposts,
                concurrency=concurrency,
            )
        )

    def _extract_author_id(self, username: str) -> str | None:
        return extract_author_id(self, username)

    def _build_story_list_url(self, author_id: str, cursor: int) -> str:
        return build_story_list_url(author_id, cursor)

    def iter_stories(
        self, username: str, *, limit: int | None = None, concurrency: int = 4,
    ):
        return _iter_stories(self, username, limit=limit, concurrency=concurrency)

    def get_stories(
        self, username: str, *, limit: int | None = None, concurrency: int = 4,
    ) -> list[Post]:
        return list(self.iter_stories(username, limit=limit, concurrency=concurrency))

    def close(self) -> None:
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
