"""Destination claims, content folders and CDN URL validation."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse

from tikstractormf.models import Media

# Match full DNS suffixes, never substrings of an attacker-controlled hostname.
_CDN_HOST_SUFFIXES = (
    ".tiktok.com",
    ".tiktokv.com",
    ".tiktokcdn.com",
    ".tiktokcdn-us.com",
    ".tiktokcdn-eu.com",
    ".muscdn.com",
    ".byteoversea.com",
    ".ibytedtos.com",
)


class DownloadClaims:
    """Recent destinations owned by one facade instance, even without --archive.

    A custom template can map *different* posts to the same filename. The
    temporary files must not race, and the second post must not silently adopt
    the first post's file as if it were its own media.
    """

    def __init__(self, capacity: int = 1024) -> None:
        self._owners: OrderedDict[Path, tuple[str, int, str]] = OrderedDict()
        self._capacity = capacity
        self._lock = threading.Lock()

    def check(self, path: Path, key: tuple[str, int, str]) -> None:
        with self._lock:
            owner = self._owners.get(path)
            if owner is not None and not path.is_file():
                self._owners.pop(path, None)
            elif owner is not None and owner != key:
                raise FileExistsError(
                    f"download target {path} belongs to another media item"
                )

    def record(self, path: Path, key: tuple[str, int, str], *, overwrite: bool = False) -> None:
        with self._lock:
            owner = self._owners.get(path)
            if owner is not None and owner != key and path.is_file() and not overwrite:
                raise FileExistsError(
                    f"download target {path} belongs to another media item"
                )
            self._owners[path] = key
            self._owners.move_to_end(path)
            if len(self._owners) > self._capacity:
                self._owners.popitem(last=False)

    def owns(self, path: Path, key: tuple[str, int, str]) -> bool:
        with self._lock:
            return self._owners.get(path) == key


# Directories that already represent one media type. Landing in one of them is
# taken as "the caller decided where things go", so no further split happens.
CONTENT_DIRS = frozenset({"photos", "videos", "profile", "posts"})


def _split_subfolder(media: Media, dest: Path) -> str | None:
    """Subdirectory for this media, or None to write straight into ``dest``.

    The folder comes from ``media.type``, while the file extension comes from
    the URL. A ``.webm`` video still lands in ``videos/``.
    """
    if media.id.endswith("_profile"):
        return None if dest.name == "profile" else "profile"
    if getattr(media, "story", False):
        return None if dest.name == "stories" else "stories"
    if dest.name in CONTENT_DIRS:
        return None
    if media.type == "video":
        return "videos"
    if media.type == "audio":
        return "audio"
    return "photos"


def is_valid_media_url(url: str) -> bool:
    """Port background.js:96-144 isValidMediaUrl, with a domain-suffix host check."""
    if not url or not isinstance(url, str):
        return False
    try:
        u = urlparse(url)
        if u.scheme != "https":
            return False
        # A fully-qualified name may arrive with a trailing dot.
        host = u.netloc.lower().rstrip(".")
        # s[1:] allows the bare registrable domain; otherwise the dot must
        # match a label boundary, not a lookalike or an evil subdomain.
        if not any(host == s[1:] or host.endswith(s) for s in _CDN_HOST_SUFFIXES):
            return False
        path = u.path.lower()
        has_ext = bool(re.search(r"\.(jpg|jpeg|png|webp|gif|mp4|webm|mov|avi)(\?|$)", path))
        has_media_path = (
            "/v/t51." in path or "/image/" in path or "/video/" in path or "/media/" in path
            or "/obj/" in path or "/tos/" in path
        )
        has_qs = bool(u.query)
        return has_ext or has_media_path or has_qs
    except Exception:
        return False
