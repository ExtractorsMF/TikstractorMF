"""Profile HTML, image and account identifier resolution."""

from __future__ import annotations

import json
import random
import re
from typing import Any, Protocol

from tikstractormf._internal.parsing.profile import profile_pic_id_from_url
from tikstractormf._internal.scraping.reports import _warn
from tikstractormf._parsing import _guess_ext, parse_profile_html
from tikstractormf.models import Media, Profile, sanitize_filename


class ProfileGateway(Protocol):
    _profile_cache: dict[str, str]
    _sec_uid_cache: dict[str, str | None]
    stop_on_restriction: bool

    def _profile_html(self, username: str) -> str | None: ...
    def _solve_challenge(self, html: str) -> bool: ...
    def _request_with_rate_limit(
        self, method: str, url: str, *, rate_limit: bool = True, **kwargs: Any
    ) -> Any: ...


def _decoy_headers() -> dict[str, str]:
    """Random headers to break the WAF fingerprint during rehydration requests."""
    def _rand(n: int) -> str:
        return "".join(random.choices("bcdfghjklmnpqrstvwxz", k=n))

    return {
        _rand(random.randint(8, 24)): _rand(random.randint(16, 32))
        for _ in range(random.randint(3, 8))
    }


def profile_html(api: ProfileGateway, username: str) -> str | None:
    if not username or not re.fullmatch(r"[A-Za-z0-9._]+", username):
        return None
    cached = api._profile_cache.get(username)
    if cached is not None:
        return cached
    url = f"https://www.tiktok.com/@{username}"
    headers = {"Referer": "https://www.tiktok.com/"}
    headers.update(_decoy_headers())
    try:
        resp = api._request_with_rate_limit("GET", url, headers=headers)
    except Exception:
        return None
    html = str(resp.text)
    if api.stop_on_restriction and 'id="cs"' in html:
        from tikstractormf.safety import SiteRestriction

        raise SiteRestriction("challenge_required: site restriction")
    # If TikTok served a JS challenge instead of rehydration data, solve it
    # and retry once (gallery-dl behaviour).
    if "__UNIVERSAL_DATA_FOR_REHYDRATION__" not in html and 'id="cs"' in html:
        if api._solve_challenge(html):
            try:
                headers = {"Referer": "https://www.tiktok.com/"}
                headers.update(_decoy_headers())
                resp = api._request_with_rate_limit(
                    "GET", url, headers=headers, rate_limit=False
                )
                html = str(resp.text)
            except Exception:
                pass
        else:
            _warn(
                f"profile challenge could not be solved for @{username}; "
                "results may be incomplete."
            )
    api._profile_cache[username] = html
    return html


def get_profile(api: ProfileGateway, username: str) -> Profile:
    username = username.lstrip("@").split("/")[0]
    try:
        html = api._profile_html(username)
        pic = None
        if html is not None:
            pic = parse_profile_html(html)
        profile_pic_media = None
        if pic:
            stem = f"{sanitize_filename(username)}_profile"
            profile_pic_media = Media(
                id=stem,
                post_id=stem,
                index=1,
                type="image",
                url=pic,
                ext=_guess_ext(pic),
                file_id=profile_pic_id_from_url(pic) or "",
            )
        return Profile(
            username=username,
            profile_pic_url=pic,
            profile_pic_media=profile_pic_media,
        )
    except Exception as e:
        raise RuntimeError(f"get_profile failed for @{username}: {e}") from e


def extract_sec_uid(api: ProfileGateway, username: str) -> str | None:
    if username in api._sec_uid_cache:
        return api._sec_uid_cache[username]
    html = api._profile_html(username)
    if not html:
        return None
    m = re.search(
        r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html,
        re.S,
    )
    if m:
        try:
            data = json.loads(m.group(1))
            scope = data.get("__DEFAULT_SCOPE__", {})
            ud = scope.get("webapp.user-detail", {})
            status_code = ud.get("statusCode")
            status_msg = ud.get("statusMsg")
            ui = ud.get("userInfo", {}) or {}
            u = ui.get("user", {}) or {}
            sec = u.get("secUid")
            if sec:
                api._sec_uid_cache[username] = str(sec)
                return api._sec_uid_cache[username]
            if status_code is not None and status_code != 0:
                _warn(
                    f"secUid not resolved for @{username}: "
                    f"statusCode={status_code} statusMsg={status_msg!r}. "
                    "This usually means the session cookies are missing/expired "
                    "or the account is private."
                )
            elif "__UNIVERSAL_DATA_FOR_REHYDRATION__" not in html:
                _warn(
                    f"secUid not resolved for @{username}: profile HTML had no "
                    "rehydration data (possible JS challenge or blocked request)."
                )
        except Exception as exc:
            _warn(f"secUid not resolved for @{username}: invalid rehydration JSON ({exc}).")
    else:
        _warn(f"secUid not resolved for @{username}: no rehydration script in profile HTML.")
    m = re.search(r"MS4wLjABAAAA[\\w-]{32,64}", html)
    if m:
        api._sec_uid_cache[username] = m.group(0)
        return api._sec_uid_cache[username]
    api._sec_uid_cache[username] = None
    return None


def extract_author_id(api: ProfileGateway, username: str) -> str | None:
    html = api._profile_html(username)
    if not html:
        _warn(f"could not fetch profile HTML for @{username}.")
        return None
    m = re.search(
        r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html,
        re.S,
    )
    if m:
        try:
            data = json.loads(m.group(1))
            scope = data.get("__DEFAULT_SCOPE__", {})
            ud = scope.get("webapp.user-detail", {})
            status_code = ud.get("statusCode")
            status_msg = ud.get("statusMsg")
            ui = ud.get("userInfo", {}) or {}
            u = ui.get("user", {}) or {}
            aid = u.get("id")
            if aid:
                return str(aid)
            if status_code is not None and status_code != 0:
                _warn(
                    f"authorId not resolved for @{username}: "
                    f"statusCode={status_code} statusMsg={status_msg!r}. "
                    "This usually means the session cookies are missing/expired "
                    "or the account is private."
                )
            elif "__UNIVERSAL_DATA_FOR_REHYDRATION__" not in html:
                _warn(
                    f"authorId not resolved for @{username}: profile HTML had no "
                    "rehydration data (possible JS challenge or blocked request)."
                )
        except Exception as exc:
            _warn(f"authorId not resolved for @{username}: invalid rehydration JSON ({exc}).")
    else:
        _warn(
            f"authorId not resolved for @{username}: no rehydration script in profile HTML."
        )
    m = re.search(r'"id"\s*:\s*"(\d{5,})"', html)
    if m:
        return m.group(1)
    return None
