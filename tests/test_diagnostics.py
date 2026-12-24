"""403 diagnostics stay private, unique, and inside their target directory."""

from __future__ import annotations

import json
import stat

import httpx
import pytest

from tikstractormf._internal.downloads import diagnostics as diagnostics_module
from tikstractormf._internal.downloads.diagnostics import _save_403_diagnostic
from tikstractormf.models import Media


def _media(media_id: str = "p1") -> Media:
    return Media(
        id=media_id,
        post_id=media_id,
        index=1,
        type="video",
        url="https://v16-webapp-prime.us.tiktok.com/video/tos/x/v.mp4?a=1",
        ext="mp4",
    )


@pytest.mark.parametrize("media_id", ["../outside", "../../escape", "a/b", "..", "a\\b"])
def test_403_diagnostic_sanitizes_media_id_and_keeps_payload(tmp_path, media_id):
    diag_dir = tmp_path / "diags"
    media = _media(media_id)
    _save_403_diagnostic(
        diag_dir,
        media=media,
        url=media.url,
        request_headers={"Cookie": "sid=secret", "X-Test": "ok"},
        response=httpx.Response(403, text="forbidden body"),
    )

    files = list(diag_dir.glob("403_*.json"))
    assert len(files) == 1
    diag = files[0].resolve()
    assert diag.is_relative_to(diag_dir.resolve())
    assert list(tmp_path.rglob("403_*.json")) == [diag]
    assert "/" not in files[0].name
    assert "\\" not in files[0].name
    assert ".." not in files[0].name

    payload = json.loads(diag.read_text(encoding="utf-8"))
    assert payload["media_id"] == media_id
    assert payload["status_code"] == 403
    assert "forbidden body" in payload["response_body_snippet"]
    assert payload["request_headers"]["Cookie"] == "[REDACTED]"
    assert payload["request_headers"]["X-Test"] == "ok"


def test_403_diagnostic_file_permissions_are_private(tmp_path):
    diag_dir = tmp_path / "diags"
    media = _media()
    _save_403_diagnostic(
        diag_dir,
        media=media,
        url=media.url,
        request_headers={},
        response=httpx.Response(403, text="forbidden body"),
    )

    files = list(diag_dir.glob("403_*.json"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600


def test_403_diagnostics_use_unique_names_within_same_millisecond(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics_module.time, "time", lambda: 1700000000.123)
    diag_dir = tmp_path / "diags"
    media = _media()
    for _ in range(2):
        _save_403_diagnostic(
            diag_dir,
            media=media,
            url=media.url,
            request_headers={},
            response=httpx.Response(403, text="forbidden body"),
        )

    files = list(diag_dir.glob("403_*.json"))
    assert len(files) == 2
    assert len({path.name for path in files}) == 2
