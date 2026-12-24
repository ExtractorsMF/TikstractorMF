"""Offline checks for the downloader compatibility facade."""

from pathlib import Path

import httpx
import pytest

from tikstractormf import downloader
from tikstractormf._internal.downloads import diagnostics as _download_diagnostics
from tikstractormf._internal.downloads import targets as _download_targets
from tikstractormf.models import Media


def test_existing_downloader_imports_still_point_to_focused_modules():
    assert downloader.DownloadClaims is _download_targets.DownloadClaims
    assert downloader.is_valid_media_url is _download_targets.is_valid_media_url
    assert downloader._split_subfolder is _download_targets._split_subfolder
    assert downloader._is_forbidden is _download_diagnostics._is_forbidden


@pytest.mark.parametrize(("kind", "expected"), [
    ("video", "videos"),
    ("image", "photos"),
    ("audio", "audio"),
])
def test_destinations_keep_media_type_even_for_different_extension(kind, expected):
    media = Media(
        id="101", post_id="101", index=1, type=kind,
        url="https://v16.tiktokcdn.com/video/101.webm", ext="webm",
    )
    assert downloader._split_subfolder(media, Path("/tmp/user")) == expected
    assert downloader._split_subfolder(media, Path("/tmp/videos")) is None


def test_http_403_detection_keeps_original_status():
    response = httpx.Response(
        403, request=httpx.Request("GET", "https://www.tiktok.com/")
    )
    error = httpx.HTTPStatusError("forbidden", request=response.request, response=response)
    assert downloader._is_forbidden(error)
    assert downloader._status_code(error) == 403
