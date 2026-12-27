"""Extract profile image data from TikTok HTML."""

from __future__ import annotations

import json as _json
import re
from urllib.parse import urlsplit

from tikstractormf.models import sanitize_filename


def _pick_best_image(candidates):
    if not candidates:
        return None
    try:
        c = max(candidates, key=lambda x: int(x.get("width", 0)))
        return c.get("url")
    except Exception:
        return candidates[0].get("url") if candidates else None


def _unescape_json_string(value: str) -> str:
    """Decode the escape sequences found in a JSON string literal."""
    try:
        result = _json.loads('"' + value + '"')
        return str(result)
    except Exception:
        return (
            value.replace(r"\u0026", "&")
            .replace(r"\u002F", "/")
            .replace(r"\u002f", "/")
            .replace(r"\/", "/")
        )


def parse_profile_html(html: str):
    """Return the profile pic URL (or None)."""
    pic = None
    m = re.search(r'"avatarLarger"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
    if m:
        pic = _unescape_json_string(m.group(1))
    if not pic:
        m = re.search(r'"avatarMedium"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
        if m:
            pic = _unescape_json_string(m.group(1))
    return pic


def profile_pic_id_from_url(url: str | None) -> str | None:
    """Best-effort stable identifier for a profile picture from its CDN URL."""
    if not url:
        return None
    try:
        path = urlsplit(url).path
    except Exception:
        return None
    seg = path.rsplit("/", 1)[-1]
    if not seg:
        return None
    stem = seg.rsplit(".", 1)[0] if "." in seg else seg
    # TikTok/other CDNs may append transform markers after '~' (e.g. ~tplv-...).
    stem = stem.split("~", 1)[0]
    parts = [p for p in stem.split("_") if p]
    numeric = [p for p in parts if p.isdigit() and len(p) >= 8]
    if numeric:
        candidate = numeric[1] if len(numeric) >= 2 else numeric[0]
        if candidate:
            return candidate
    clean = sanitize_filename(stem, max_length=180)
    if len(clean) > 180:
        clean = clean[:180].strip("_")
    return clean or None
