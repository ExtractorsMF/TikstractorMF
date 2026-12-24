"""Extract profile image data from TikTok HTML."""

from __future__ import annotations

import json as _json
import re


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
