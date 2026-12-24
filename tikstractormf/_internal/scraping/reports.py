"""Counters and warnings shared by profile and listing operations."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any


def _warn(message: str) -> None:
    print(f"tikstractormf: {message}", file=sys.stderr, flush=True)


@dataclass
class ScrapeReport:
    posts: int = 0
    media: int = 0
    unparsed: int = 0
    reposts_skipped: int = 0
    no_media: int = 0
    pages_fetched: int = 0
    truncated: bool = False
    stop_reason: str = ""
    used_fallback: bool = False
    fallback_reason: str = ""
    api_error: str = ""
    limit: int | None = None
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    filtered: int = 0
    profile_pic: bool = False
    # stories are tracked separately so they never clobber the posts counters
    stories: int = 0
    story_media: int = 0


def _finish_report(report: ScrapeReport, posts: list[Any]) -> None:
    report.posts = len(posts)
    report.media = sum(len(getattr(p, "media", ())) for p in posts)
    report.no_media = sum(1 for p in posts if not getattr(p, "media", ()))
