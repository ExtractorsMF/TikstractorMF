"""Story pagination and reporting for the TikTok API facade."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

from tikstractormf._parsing import parse_story_item
from tikstractormf.models import Post


def build_story_list_url(author_id: str, cursor: int) -> str:
    params = {
        "aid": "1988",
        "app_name": "tiktok_web",
        "device_platform": "web_pc",
        "authorId": author_id,
        "count": "4",
        "cursor": str(cursor),
        "loadBackward": "false",
    }
    return "https://www.tiktok.com/api/story/item_list/?" + urlencode(params)


def iter_stories(api: Any, username: str, *, limit: int | None = None,
                 concurrency: int = 4) -> Iterator[Post]:
    # Keep the facade's lazy iteration and method injection points: callers
    # can still override _extract_author_id and _request_with_rate_limit.
    username = username.lstrip("@").split("/")[0]
    report = api.last_report
    if report is None:
        from tikstractormf._internal.scraping.reports import ScrapeReport

        report = ScrapeReport(limit=limit)
        api.last_report = report

    author_id = api._extract_author_id(username)
    if not author_id:
        from tikstractormf._internal.scraping.reports import _warn

        _warn(f"could not resolve authorId for @{username}.")
        return

    seen_cursors: set[int] = set()
    cursor = 0
    seen_ids: set[str] = set()
    pages = 0

    while True:
        if limit is not None and report.stories >= limit:
            break
        if cursor in seen_cursors:
            break
        seen_cursors.add(cursor)
        pages += 1
        url = api._build_story_list_url(author_id, cursor)
        try:
            resp = api._request_with_rate_limit(
                "GET",
                url,
                headers={
                    "Accept": "application/json, text/plain, */*",
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Referer": f"https://www.tiktok.com/@{username}",
                },
            )
        except Exception as exc:
            report.api_error = str(exc)
            break
        try:
            data = resp.json()
        except Exception as exc:
            report.api_error = f"invalid json: {exc}"
            break

        items = data.get("itemList") or data.get("item_list") or []
        if not items:
            break

        page_ids: list[str] = []
        for it in items:
            sid = str(it.get("id") or "")
            if not sid or sid in seen_ids:
                continue
            seen_ids.add(sid)
            page_ids.append(sid)
            if limit is not None and report.stories + len(page_ids) >= limit:
                break

        # Stories need no rehydration; parse directly.
        parsed_page: set[str] = set()
        for it in items:
            sid = str(it.get("id") or "")
            if sid not in page_ids or sid in parsed_page:
                continue
            post = parse_story_item(
                it,
                fallback_username=username,
                extract_audio=bool(getattr(api, "extract_audio", True)),
            )
            if not post:
                continue
            parsed_page.add(sid)
            report.stories += 1
            report.story_media += len(post.media)
            yield post
            if limit is not None and report.stories >= limit:
                break

        if limit is not None and report.stories >= limit:
            break

        has_more = data.get("HasMoreAfter")
        if has_more is None:
            has_more = data.get("hasMore")
        if not has_more:
            break
        new_cursor = data.get("MaxCursor")
        try:
            new_cursor = int(new_cursor)
        except (TypeError, ValueError):
            break
        if not new_cursor or new_cursor == cursor:
            break
        cursor = new_cursor

    report.used_fallback = False
    # Track stories separately so they never clobber the posts counters.
    if not report.stories:
        from tikstractormf._internal.scraping.reports import _warn

        _warn(f"no stories found for @{username}.")
