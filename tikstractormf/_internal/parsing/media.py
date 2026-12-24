"""Shared extraction of media URLs from TikTok item payloads.

Keep URL selection independent of the post/story orchestration: both parsers
must resolve the same nested image fields and file extensions consistently.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

_AUDIO_MIME_EXT = {
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/aac": "aac",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
}


def _guess_ext(url: str, format_hint: str | None = None) -> str:
    # format_hint comes from the JSON (video.format, mime_type, etc.)
    if format_hint:
        fh = format_hint.lower().strip(".")
        if fh in {"jpg", "jpeg", "png", "webp", "gif", "avif", "heic", "bmp",
                  "mp4", "webm", "mov", "m4v", "mp3", "m4a", "aac", "wav", "ogg"}:
            return "jpeg" if fh == "jpeg" else fh
        if fh in _AUDIO_MIME_EXT:
            return _AUDIO_MIME_EXT[fh]
        if "mp4" in fh:
            return "mp4"
        if "webp" in fh:
            return "webp"
        if "png" in fh:
            return "png"
    path = urlparse(url).path.lower()
    last_segment = path.rsplit("/", 1)[-1]
    suffix = last_segment.rsplit(".", 1)[-1] if "." in last_segment else ""
    if suffix in {"jpg", "jpeg", "png", "webp", "gif", "avif", "heic", "bmp"}:
        return suffix
    video = {"mp4", "webm", "mov", "m4v"}
    if suffix in video:
        return suffix
    if suffix in {"mp3", "m4a", "aac", "wav", "ogg"}:
        return suffix
    # inspect query string for mime_type / format
    qs = parse_qs(urlparse(url).query)
    mime = (qs.get("mime_type") or qs.get("mime") or [""])[0].lower()
    fmt = (qs.get("format") or qs.get("file_format") or [""])[0].lower()
    if mime in _AUDIO_MIME_EXT:
        return _AUDIO_MIME_EXT[mime]
    if fmt in {"mp3", "m4a", "aac", "wav", "ogg"}:
        return fmt
    if "video" in mime or fmt in {"mp4", "webm", "mov", "m4v"}:
        if "webm" in mime or fmt == "webm":
            return "webm"
        if "mov" in mime or fmt == "mov":
            return "mov"
        return "mp4"
    if "webp" in mime or fmt == "webp":
        return "webp"
    if "png" in mime or fmt == "png":
        return "png"
    low = url.lower()
    if ".mp4" in low or ".webm" in low or ".mov" in low:
        return "mp4" if ".mp4" in low else ("webm" if ".webm" in low else "mov")
    # Heuristic for extensionless CDN URLs (e.g. profile pics): look for a
    # known image token anywhere in the URL before falling back to jpg.
    if "webp" in low:
        return "webp"
    if "png" in low:
        return "png"
    if "jpeg" in low or "jpg" in low:
        return "jpg"
    return "jpg"


def _image_urls(image: object) -> tuple[str | None, list[str]]:
    """Choose the first usable image URL and preserve distinct alternatives.

    TikTok uses strings, urlList dictionaries, and nested image objects for the
    same field. A malformed image must not make the whole carousel disappear.
    """
    if not isinstance(image, dict):
        return None, []

    candidates: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, str):
            if value and value not in candidates:
                candidates.append(value)
        elif isinstance(value, dict):
            urls = value.get("urlList") or value.get("UrlList") or []
            if isinstance(urls, list):
                for url in urls:
                    if isinstance(url, str) and url and url not in candidates:
                        candidates.append(url)
            nested_url = value.get("url")
            if isinstance(nested_url, str) and nested_url and nested_url not in candidates:
                candidates.append(nested_url)

    collect(image.get("imageURL"))
    collect(image.get("displayImage"))
    collect(image.get("url"))
    nested = image.get("image")
    if isinstance(nested, dict):
        collect(nested.get("url"))
        collect(nested.get("imageURL"))
    return (candidates[0], candidates[1:]) if candidates else (None, [])
