"""Stream creator pages and rehydrate posts without retaining a full profile."""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import urlencode

from tikstractormf._internal.scraping.reports import ScrapeReport, _finish_report, _warn
from tikstractormf._parsing import parse_item
from tikstractormf.models import Post


def build_item_list_url(secuid: str, cursor: int, device_id: str) -> str:
    import random as _random

    params = {
        "aid": "1988",
        "app_language": "en",
        "app_name": "tiktok_web",
        "browser_language": "en-US",
        "browser_name": "Mozilla",
        "browser_online": "true",
        "browser_platform": "Win32",
        "browser_version": "5.0 (Windows)",
        "channel": "tiktok_web",
        "cookie_enabled": "true",
        "device_id": device_id,
        "device_platform": "web_pc",
        "focus_state": "true",
        "from_page": "user",
        "history_len": "2",
        "is_fullscreen": "false",
        "is_page_visible": "true",
        "language": "en",
        "os": "windows",
        "priority_region": "",
        "referer": "",
        "region": "US",
        "screen_height": "1080",
        "screen_width": "1920",
        "tz_name": "UTC",
        "verifyFp": "verify_" + "".join(
            _random.choices("0123456789abcdef", k=7)
        ),
        "webcast_language": "en",
        "secUid": secuid,
        "type": "1",
        "count": "15",
        "cursor": str(cursor),
    }
    return "https://www.tiktok.com/api/creator/item_list/?" + urlencode(params)


def iter_posts(
    api: Any, username: str, *, limit: int | None = None, exclude_reposts: bool = True,
    concurrency: int = 4,
) -> Iterator[Post]:
    username = username.lstrip("@").split("/")[0]
    report = ScrapeReport(limit=limit)
    api.last_report = report

    secuid = api._extract_sec_uid(username)
    if not secuid:
        _warn(f"could not resolve secUid for @{username}.")
        report.used_fallback = False
        report.stop_reason = "secUid not resolved"
        report.api_error = report.api_error or "could not resolve secUid"
        _finish_report(report, [])
        return

    # Rehydrate each item_list page before asking for the next one, so the
    # signed CDN URLs remain fresh while the CLI consumes the iterator.
    candidate_count = 0
    item_by_id: OrderedDict[str, dict] = OrderedDict()
    api._item_by_id = item_by_id
    seen_page_items: set[str] = set()
    seen_cursors: set[int] = set()
    cursor = int(time.time()) * 1000
    pages = 0
    seen_ids: set[str] = set()
    done_total = 0

    def _fetch_one(pid: str) -> tuple[str, Post | None]:
        post = api._fetch_post_from_page(username, pid, item=item_by_id.get(pid))
        if not post:
            post = parse_item(
                item_by_id.get(pid, {}), fallback_username=username,
                extract_audio=api.extract_audio,
            )
        return pid, post

    while True:
        if limit is not None and candidate_count >= limit:
            break
        if cursor in seen_cursors:
            report.truncated = True
            report.stop_reason = "repeated cursor"
            break
        seen_cursors.add(cursor)
        pages += 1
        url = api._build_item_list_url(secuid, cursor)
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
            report.truncated = True
            report.stop_reason = "api error"
            break
        try:
            data = resp.json()
        except Exception as exc:
            report.api_error = f"invalid json: {exc}"
            report.truncated = True
            report.stop_reason = "invalid json"
            break

        items = data.get("itemList") or data.get("item_list") or []
        if not items:
            break

        page_ids: list[str] = []
        for it in items:
            author = it.get("author") or {}
            if exclude_reposts:
                author_username = author.get("uniqueId")
                is_repost = False
                if (
                    author_username
                    and str(author_username).lower() != username.lower()
                ):
                    is_repost = True
                if it.get("originalItem") is True:
                    is_repost = True
                if is_repost:
                    report.reposts_skipped += 1
                    continue
            post_id = str(it.get("id") or "")
            if not post_id or post_id in seen_page_items:
                continue
            seen_page_items.add(post_id)
            item_by_id[post_id] = it
            candidate_count += 1
            page_ids.append(post_id)
            if limit is not None and candidate_count >= limit:
                break

        report.pages_fetched = pages
        if api.verbose:
            _warn(f"listing posts… page {pages} ({candidate_count} found)")

        if page_ids:
            total_page = len(page_ids)
            workers = max(1, min(concurrency, total_page))
            done_page = 0

            def _ordered_results(ids=page_ids, worker_count=workers):
                if api.stop_on_restriction:
                    # No queued requests may remain after a 403/429.
                    for pid in ids:
                        yield _fetch_one(pid)
                else:
                    with ThreadPoolExecutor(max_workers=worker_count) as ex:
                        futures = {ex.submit(_fetch_one, pid): pid for pid in ids}
                        for fut in as_completed(futures):
                            yield fut.result()

            for _pid, post in _ordered_results():
                done_page += 1
                done_total += 1
                if done_page == total_page or done_page % 5 == 0:
                    if api.verbose:
                        _warn(f"fetching posts… {done_total}/{candidate_count}")
                if post and post.id not in seen_ids:
                    seen_ids.add(post.id)
                    report.posts += 1
                    report.media += len(post.media)
                    if not post.media:
                        report.no_media += 1
                    yield post
                elif not post:
                    report.unparsed += 1
            # The current page can be larger than the requested count.
            while len(item_by_id) > 256:
                item_by_id.popitem(last=False)

        if limit is not None and candidate_count >= limit:
            break

        has_more = data.get("hasMore")
        if has_more is None:
            has_more = data.get("hasMorePrevious")
        if has_more is None:
            has_more = data.get("has_more")
        if not has_more:
            break
        try:
            new_cursor = int(items[-1].get("createTime", 0)) * 1000
        except (TypeError, ValueError):
            report.truncated = True
            report.stop_reason = "cursor parse failed"
            break
        if not new_cursor or new_cursor == cursor:
            report.truncated = True
            report.stop_reason = "cursor did not advance"
            break
        cursor = new_cursor

    report.used_fallback = False
    if report.api_error:
        report.truncated = True
        if not report.stop_reason:
            report.stop_reason = "api error"
    if not report.posts:
        _warn(f"no posts found for @{username}. The account may be empty or private.")
