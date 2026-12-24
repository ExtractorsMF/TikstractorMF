"""Regression tests for sanitizing filenames and media extensions."""

from __future__ import annotations

import httpx

from tikstractormf.downloader import DownloadStatus, download_media
from tikstractormf.models import (
    Media,
    extract_post_id,
    sanitize_filename,
    sanitize_media_filename,
)


def test_sanitize_filename_keeps_legacy_behavior():
    assert sanitize_filename("a/b..c?d:e*f|g<h>i") == "a_b_c_d_e_f_g_h_i"
    assert sanitize_filename("x" * 150) == "x" * 100


def test_sanitize_media_filename_preserves_extension():
    stem = "a" * 150
    result = sanitize_media_filename(f"{stem}.mp4")
    assert len(result) == 100
    assert result.endswith(".mp4")
    assert result == "a" * 96 + ".mp4"


def test_sanitize_media_filename_keeps_longish_extension():
    result = sanitize_media_filename("b" * 99 + ".jpeg")
    assert len(result) <= 100
    assert result.endswith(".jpeg")


def test_sanitize_media_filename_handles_short_and_invalid_extensions():
    assert sanitize_media_filename("short.mp4") == "short.mp4"
    assert sanitize_media_filename("a" * 150).startswith("a" * 100)
    long_ext = "a" * 80 + "." + "x" * 50
    assert sanitize_media_filename(long_ext) == long_ext[:100]


def test_download_with_long_template_preserves_extension(tmp_path):
    media = Media(
        id="123", post_id="123", index=1, type="video",
        url="https://v16.tiktokcdn.com/video/123.mp4", ext="mp4",
    )
    client = httpx.Client(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, content=b"video")
    ))
    template = "{username}" + "x" * 120 + ".{extension}"
    with client:
        outcome = download_media(
            media, tmp_path, client=client, rate_limit=False,
            filename_template=template, username="person",
        )
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path.name.endswith(".mp4")
    assert len(outcome.path.name) <= 100


def test_legacy_helpers_remain_compatible():
    media = Media(
        id="123", post_id="123", index=1, type="image",
        url="https://p16.tiktokcdn.com/123.jpg", ext="jpg",
    )
    assert media.filename(prefix="ignored") == "123.jpg"
    assert extract_post_id("https://www.tiktok.com/@person/post/456?x=1") == "456"
    assert extract_post_id("https://www.tiktok.com/@person") is None
