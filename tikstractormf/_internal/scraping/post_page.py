"""Resolve a single post page, falling back to its item_list payload."""

from __future__ import annotations

import json
import re
from typing import Any

from tikstractormf._internal.scraping.profile import _decoy_headers
from tikstractormf._parsing import parse_item
from tikstractormf.models import Post


def fetch_post_from_page(
    api: Any, username: str, post_id: str, item: dict[str, Any] | None = None,
    kind: str = "video",
) -> Post | None:
    if item is None:
        item = getattr(api, "_item_by_id", {}).get(post_id)
    if item is not None and str(item.get("id")) != post_id:
        item = None

    url = f"https://www.tiktok.com/@{username}/{kind}/{post_id}"
    try:
        req_headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": url,
        }
        req_headers.update(_decoy_headers())
        resp = api._request_with_rate_limit(
            "GET",
            url,
            rate_limit=False,
            headers=req_headers,
        )
        # JS challenge handling: if served a challenge, solve and retry once.
        text_body = getattr(resp, "text", "")
        if api.stop_on_restriction and 'id="cs"' in text_body:
            from tikstractormf.safety import SiteRestriction

            raise SiteRestriction("challenge_required: site restriction")
        if (
            resp.status_code == 200
            and "__UNIVERSAL_DATA_FOR_REHYDRATION__" not in text_body
            and 'id="cs"' in text_body
        ):
            if api._solve_challenge(resp.text):
                try:
                    req_headers = {
                        "Accept": (
                            "text/html,application/xhtml+xml,application/xml;"
                            "q=0.9,*/*;q=0.8"
                        ),
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/131.0.0.0 Safari/537.36"
                        ),
                        "Referer": url,
                    }
                    req_headers.update(_decoy_headers())
                    resp = api._request_with_rate_limit(
                        "GET", url, rate_limit=False, headers=req_headers,
                    )
                except Exception:
                    pass
    except Exception:
        if api.stop_on_restriction:
            raise
        # Rehydrated URL unavailable (e.g. 403): fall back to the
        # downloadAddr/playAddr captured in the item_list payload.
        if item:
            return parse_item(
                item, fallback_username=username, extract_audio=api.extract_audio,
            )
        return None
    m = re.search(
        r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        resp.text,
        re.S,
    )
    if not m:
        if item:
            return parse_item(
                item, fallback_username=username, extract_audio=api.extract_audio,
            )
        return None
    try:
        data = json.loads(m.group(1))
    except Exception:
        if item:
            return parse_item(
                item, fallback_username=username, extract_audio=api.extract_audio,
            )
        return None
    scope = data.get("__DEFAULT_SCOPE__", {})
    vd = scope.get("webapp.video-detail", {})
    ii = vd.get("itemInfo", {}) or {}
    item_struct = ii.get("itemStruct")
    if not item_struct:
        if item:
            return parse_item(
                item, fallback_username=username, extract_audio=api.extract_audio,
            )
        return None
    post = parse_item(
        item_struct, fallback_username=username, extract_audio=api.extract_audio,
    )
    # The requested page may serve unrelated/stale rehydration data.
    # Never report a different publication under the requested id.
    if post and post.id != post_id:
        post = None
    if not post and item:
        fallback = parse_item(
            item, fallback_username=username, extract_audio=api.extract_audio,
        )
        return fallback if fallback and fallback.id == post_id else None
    if post and kind == "photo":
        post.permalink = url
    return post
