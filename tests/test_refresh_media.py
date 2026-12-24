"""Public refresh_media facade and CLI retry flow."""

from __future__ import annotations

import httpx
from typer.testing import CliRunner

from tikstractormf import cli
from tikstractormf.api import ScrapeReport
from tikstractormf.client import Tiktokscraper
from tikstractormf.downloader import DownloadOutcome, DownloadStatus
from tikstractormf.models import Media, Post


def _media(index: int, suffix: str = "old") -> Media:
    return Media(
        id=f"999_{index}",
        post_id="999",
        index=index,
        type="video",
        url=f"https://v16.tiktokcdn.com/video/999_{index}_{suffix}.mp4",
        ext="mp4",
    )


def _post(*medias: Media) -> Post:
    return Post(
        id="999",
        permalink="https://www.tiktok.com/@person/video/999",
        username="person",
        datetime_iso="2024-01-02T00:00:00+00:00",
        media=list(medias),
    )


def test_refresh_media_returns_matching_index(monkeypatch):
    scraper = Tiktokscraper({}, impersonate=None, rate_limit=False)
    try:
        fresh = (_media(2, "fresh"), _media(3, "fresh"))
        monkeypatch.setattr(
            scraper.api, "_fetch_post_from_page", lambda *_a, **_kw: _post(*fresh)
        )
        result = scraper.refresh_media("@person", "999", 3)
        assert result is not None
        assert result.index == 3
        assert result.url == fresh[1].url
    finally:
        scraper.close()


def test_refresh_media_returns_none_when_post_or_index_missing(monkeypatch):
    scraper = Tiktokscraper({}, impersonate=None, rate_limit=False)
    try:
        monkeypatch.setattr(
            scraper.api, "_fetch_post_from_page", lambda *_a, **_kw: None
        )
        assert scraper.refresh_media("person", "999", 1) is None

        monkeypatch.setattr(
            scraper.api,
            "_fetch_post_from_page",
            lambda *_a, **_kw: _post(_media(1)),
        )
        assert scraper.refresh_media("person", "999", 2) is None
    finally:
        scraper.close()


def test_refresh_media_passes_clean_username_item_and_kind(monkeypatch):
    scraper = Tiktokscraper({}, impersonate=None, rate_limit=False)
    try:
        calls = []
        sentinel_item = {"id": "999"}
        scraper.api._item_by_id["999"] = sentinel_item

        def fetch(username, post_id, **kwargs):
            calls.append((username, post_id, kwargs))
            return _post(_media(1, "fresh"))

        monkeypatch.setattr(scraper.api, "_fetch_post_from_page", fetch)
        result = scraper.refresh_media("@person/video", "999", 1, kind="photo")

        assert result is not None and result.url.endswith("_fresh.mp4")
        assert calls == [
            ("person", "999", {"item": sentinel_item, "kind": "photo"})
        ]
    finally:
        scraper.close()


def test_cli_retries_once_with_refreshed_media(tmp_path, monkeypatch):
    import tikstractormf.client as client_module

    attempts = []
    refreshes = []

    class RefreshScraper:
        def __init__(self, cookies, **kwargs):
            self.last_report = ScrapeReport()
            self.download = self._download
            self.download_profile_pic = lambda *_a, **_kw: None
            self.close = lambda: None

        def iter_posts(self, username, *, limit=None, concurrency=4):
            self.last_report.posts = 1
            self.last_report.media = 1
            yield _post(_media(1))

        def iter_stories(self, username, *, limit=None, concurrency=4):
            return iter(())

        def get_profile(self, username):
            raise AssertionError("profile should not be requested")

        def _download(self, media, dest, **kwargs):
            attempts.append(media.url)
            if len(attempts) == 1:
                request = httpx.Request("GET", media.url)
                response = httpx.Response(403, request=request)
                raise httpx.HTTPStatusError("403", request=request, response=response)
            return DownloadOutcome(
                dest / "videos" / f"{media.post_id}.mp4", DownloadStatus.DOWNLOADED
            )

        def refresh_media(self, username, post_id, index, *, kind="video"):
            refreshes.append((username, post_id, index, kind))
            return _media(index, "fresh")

    monkeypatch.setattr(client_module, "Tiktokscraper", RefreshScraper)
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    result = CliRunner().invoke(
        cli.app,
        [
            "--cookies", str(cookies), "--dest", str(tmp_path / "dl"),
            "--include", "posts", "@person",
        ],
    )

    assert result.exit_code == 0, result.output
    assert refreshes == [("person", "999", 1, "video")]
    assert attempts == [
        "https://v16.tiktokcdn.com/video/999_1_old.mp4",
        "https://v16.tiktokcdn.com/video/999_1_fresh.mp4",
    ]
