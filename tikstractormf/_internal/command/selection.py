"""Interpret CLI target and content flags without performing I/O."""

from __future__ import annotations

import re
from urllib.parse import urlparse

VALID_TYPES = {"posts", "stories", "profile"}


def parse_target(target: str) -> tuple[str, str | None, str]:
    """Return username, optional publication id, and publication kind."""
    if "tiktok.com" in target:
        match = re.search(r"/@([^/]+)", target)
        if match:
            username = match.group(1)
        else:
            username = target.strip().rstrip("/").split("/")[-1].lstrip("@")
    else:
        username = target.lstrip("@").split("/")[0]

    post_id = None
    post_kind = "video"
    parsed_target = urlparse(target)
    hostname = (parsed_target.hostname or "").lower()
    if hostname == "tiktok.com" or hostname.endswith(".tiktok.com"):
        match = re.search(r"/(video|photo)/(\d+)(?:/|$)", parsed_target.path)
        if match:
            post_kind, post_id = match.groups()
    return username, post_id, post_kind


def _split_content_values(values: list[str] | None) -> list[str]:
    out = []
    for value in values or []:
        for part in str(value).replace(",", " ").split():
            part = part.strip().lower()
            if part:
                out.append(part)
    return out


def select_content(
    include: list[str] | None,
    exclude: list[str] | None,
    *,
    stories_only: bool,
    profile_pic_only: bool,
    post_id: str | None,
) -> tuple[set[str], bool]:
    """Return selected content and whether include overrides a legacy-only flag."""
    raw_include = _split_content_values(include)
    raw_exclude = _split_content_values(exclude)
    for val in raw_include + raw_exclude:
        if val not in VALID_TYPES:
            raise ValueError(
                f"unknown content type: {val!r} "
                f"(valid: {', '.join(sorted(VALID_TYPES))})"
            )
    warn_precedence = include is not None and (stories_only or profile_pic_only)
    if include is not None:
        selected = set(raw_include)
    elif stories_only:
        selected = {"stories"}
    elif profile_pic_only:
        selected = {"profile"}
    elif post_id:
        selected = {"posts"}
    else:
        selected = {"posts", "stories", "profile"}
    selected -= set(raw_exclude)
    return selected, warn_precedence
