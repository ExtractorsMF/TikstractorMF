"""Characterization tests for ScrapMF's TikTok provider.

The Rust provider passes the URL as the final argument, always supplies
--stop-on-restriction, optionally supplies --archive and templates, and reads
one stdout line per reported media. Its archive bridge injects JSONL entries
with only post_id and index. Keep these tests offline: changes to the plugin
contract should be deliberate and coordinated with ScrapMF.
"""

import json

import pytest
from typer.testing import CliRunner

from tikstractormf.api import ScrapeReport
from tikstractormf.archive import DownloadLedger, ledger_path_for
from tikstractormf.cli import app
from tikstractormf.downloader import DownloadOutcome, DownloadStatus, download_media
from tikstractormf.models import Media, Post, Profile
from tikstractormf.safety import SiteRestriction


@pytest.fixture
def plugin(monkeypatch):
    """Run the real CLI while replacing only the network-facing facade."""
    from tikstractormf import client

    instances = []

    class OfflineScraper:
        def __init__(self, cookies, **kwargs):
            self.cookies = cookies
            self.options = kwargs
            self.diagnostics_dir = kwargs.get("diagnostics_dir")
            self.last_report = ScrapeReport()
            self.calls = []
            self.status = DownloadStatus.DOWNLOADED
            self.restriction = None
            instances.append(self)

        def iter_posts(self, username, *, limit=None, concurrency=4):
            self.calls.append(("posts", username, limit, concurrency))
            self.last_report.posts = 1
            self.last_report.media = 1
            yield self._post("123")

        def _post(self, post_id):
            return Post(
                id=post_id,
                permalink=f"https://www.tiktok.com/@person/video/{post_id}",
                username="person",
                datetime_iso="2024-01-02T00:00:00+00:00",
                media=[Media(
                    id=post_id, post_id=post_id, index=1, type="video",
                    url=f"https://v16.tiktokcdn.com/video/{post_id}.mp4", ext="mp4",
                )],
            )

        def get_post(self, username, post_id, *, kind="video"):
            self.calls.append(("post", username, post_id, kind))
            return self._post(post_id)

        def iter_stories(self, username, *, limit=None, concurrency=4):
            self.calls.append(("stories", username, limit, concurrency))
            return iter(())

        def get_profile(self, username):
            self.calls.append(("profile", username))
            return Profile(
                username=username, profile_pic_url="https://p16.tiktokcdn.com/avatar.jpg"
            )

        def download(self, media, dest, **kwargs):
            self.calls.append(("download", media.id, dest, kwargs))
            if self.restriction:
                raise self.restriction
            return DownloadOutcome(dest / "videos" / "123.mp4", self.status)

        def download_profile_pic(self, username, dest, **kwargs):
            self.calls.append(("avatar", username, dest, kwargs))
            return DownloadOutcome(dest / "profile" / "avatar.jpg", self.status)

        def close(self):
            self.calls.append(("close",))

    monkeypatch.setattr(client, "Tiktokscraper", OfflineScraper)
    return instances


def _invoke(tmp_path, *args):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    return CliRunner().invoke(
        app, ["--cookies", str(cookies), "--dest", str(tmp_path / "dl"), *args]
    )


def test_scrapmf_profile_invocation_and_stdout(tmp_path, plugin):
    result = _invoke(
        tmp_path,
        "--archive",
        "--cooldown", "2000",
        "--rps", "0.50",
        "--batch-cooldown", "60000",
        "--filename-template", "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}",
        "--directory-template", "person/tiktok/{username}/posts",
        "--stop-on-restriction",
        "https://www.tiktok.com/@person",
    )

    assert result.exit_code == 0, result.output
    scraper = plugin[0]
    assert scraper.options["archive"] is True
    assert scraper.options["archive_root"] == tmp_path / "dl"
    assert scraper.options["stop_on_restriction"] is True
    assert scraper.options["cooldown_ms"] == 2000
    assert scraper.options["rps"] == 0.5
    assert scraper.options["cooldown_after_100_ms"] == 60000
    assert [call[0] for call in scraper.calls if call[0] in {"posts", "stories", "avatar"}] == [
        "posts", "stories", "avatar"
    ]
    download = next(call for call in scraper.calls if call[0] == "download")
    assert download[2] == tmp_path / "dl/person/tiktok/person/posts"
    assert download[3]["filename_template"] == (
        "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"
    )
    assert download[3]["date_iso"] == "2024-01-02T00:00:00+00:00"
    assert "123 -> " in result.stdout
    assert "summary — " in result.stderr
    assert "downloaded: 1" in result.stderr
    assert scraper.calls[-1] == ("close",)


@pytest.mark.parametrize("target,expected", [
    ("https://www.tiktok.com/@person/stories", ("stories",)),
])
def test_scrapmf_url_routing_baseline(tmp_path, plugin, target, expected):
    args = ["--stories-only"] if target.endswith("/stories") else []
    result = _invoke(tmp_path, "--stop-on-restriction", *args, target)

    assert result.exit_code == 0, result.output
    assert tuple(
        call[0] for call in plugin[0].calls if call[0] in {"posts", "stories", "avatar"}
    ) == expected


@pytest.mark.parametrize("kind", ["video", "photo"])
def test_scrapmf_publication_url_selects_only_requested_id(tmp_path, plugin, kind):
    result = _invoke(
        tmp_path, "--stop-on-restriction", "--archive",
        f"https://www.tiktok.com/@person/{kind}/999?lang=en",
    )

    assert result.exit_code == 0, result.output
    assert [c for c in plugin[0].calls if c[0] == "post"] == [
        ("post", "person", "999", kind)
    ]
    assert not any(c[0] in {"posts", "stories", "profile", "avatar"} for c in plugin[0].calls)
    assert "999 -> " in result.stdout
    assert "123 -> " not in result.stdout
    assert "posts: 1" in result.stderr


def test_scrapmf_publication_id_mismatch_fails_closed(tmp_path, plugin, monkeypatch):
    from tikstractormf import client

    original = client.Tiktokscraper

    class WrongPostScraper(original):
        def get_post(self, username, post_id, *, kind="video"):
            self.calls.append(("post", username, post_id))
            return self._post("123")

    monkeypatch.setattr(client, "Tiktokscraper", WrongPostScraper)
    result = _invoke(
        tmp_path, "--stop-on-restriction", "https://www.tiktok.com/@person/video/999"
    )
    assert result.exit_code != 0
    assert "publication 999 not found" in result.stderr
    assert result.stdout == ""
    assert not any(c[0] == "download" for c in plugin[0].calls)


def test_scrapmf_avatar_only_and_dry_run(tmp_path, plugin):
    avatar = _invoke(
        tmp_path, "--profile-pic-only", "--stop-on-restriction",
        "https://www.tiktok.com/@person",
    )
    assert avatar.exit_code == 0, avatar.output
    assert "profile pic -> " in avatar.stdout
    assert "DownloadOutcome(" not in avatar.stdout
    assert not any(call[0] in {"posts", "stories"} for call in plugin[0].calls)

    dry = _invoke(
        tmp_path, "--get-urls", "--stop-on-restriction",
        "https://www.tiktok.com/@person",
    )
    assert dry.exit_code == 0, dry.output
    assert dry.stdout.splitlines() == [
        "https://v16.tiktokcdn.com/video/123.mp4",
        "https://p16.tiktokcdn.com/avatar.jpg",
    ]
    assert not any(call[0] in {"download", "avatar"} for call in plugin[1].calls)


@pytest.mark.parametrize("profile_only", [False, True])
def test_blocked_profile_never_reports_download(tmp_path, plugin, monkeypatch, profile_only):
    from tikstractormf import client

    original = client.Tiktokscraper

    class BlockedProfileScraper(original):
        def __init__(self, cookies, **kwargs):
            super().__init__(cookies, **kwargs)
            self.status = DownloadStatus.BLOCKED

    monkeypatch.setattr(client, "Tiktokscraper", BlockedProfileScraper)
    mode = ["--profile-pic-only"] if profile_only else ["--include", "profile"]
    result = _invoke(
        tmp_path, *mode, "--skip-on-403", "https://www.tiktok.com/@person"
    )

    assert result.exit_code == (1 if profile_only else 0)
    assert result.stdout == ""
    assert "profile pic" not in result.stderr
    assert "blocked (403)" in result.stderr
    if not profile_only:
        assert "failed: 1" in result.stderr
        assert "profile pic: 1" not in result.stderr


@pytest.mark.parametrize("profile_only", [False, True])
def test_failed_profile_does_not_report_success(tmp_path, plugin, monkeypatch, profile_only):
    from tikstractormf import client

    original = client.Tiktokscraper

    class FailedProfileScraper(original):
        def download_profile_pic(self, username, dest, **kwargs):
            raise RuntimeError("avatar unavailable")

    monkeypatch.setattr(client, "Tiktokscraper", FailedProfileScraper)
    mode = ["--profile-pic-only"] if profile_only else ["--include", "profile"]
    result = _invoke(tmp_path, *mode, "https://www.tiktok.com/@person")

    assert result.exit_code == (1 if profile_only else 0)
    assert result.stdout == ""
    assert "profile pic failed: avatar unavailable" in result.stderr
    assert "profile pic: 1" not in result.stderr
    if not profile_only:
        assert "failed: 1" in result.stderr


@pytest.mark.parametrize("status", [DownloadStatus.SKIPPED, DownloadStatus.ADOPTED])
def test_scrapmf_existing_media_stdout_baseline(tmp_path, plugin, monkeypatch, status):
    # ScrapMF always enables safe mode, which only reports new files to its
    # on_file hook; skipped/adopted media still count in stderr's summary.
    from tikstractormf import client

    original = client.Tiktokscraper

    class ExistingMediaScraper(original):
        def __init__(self, cookies, **kwargs):
            super().__init__(cookies, **kwargs)
            self.status = status

    monkeypatch.setattr(client, "Tiktokscraper", ExistingMediaScraper)
    result = _invoke(
        tmp_path, "--include", "posts", "--stop-on-restriction",
        "https://www.tiktok.com/@person",
    )

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert "downloaded: 0" in result.stderr
    assert "skipped: 1" in result.stderr


def test_scrapmf_restriction_exits_and_preserves_retry_after(tmp_path, plugin, monkeypatch):
    # A restriction arrives on stderr before ScrapMF's process guard stops the run.
    from tikstractormf import client

    original = client.Tiktokscraper

    class RestrictedScraper(original):
        def __init__(self, cookies, **kwargs):
            super().__init__(cookies, **kwargs)
            self.restriction = SiteRestriction(
                "HTTP Error 429: site restriction; Retry-After: 60"
            )

    monkeypatch.setattr(client, "Tiktokscraper", RestrictedScraper)
    result = _invoke(
        tmp_path, "--stop-on-restriction", "https://www.tiktok.com/@person"
    )

    assert result.exit_code != 0
    assert "HTTP Error 429" in result.stderr
    assert "Retry-After: 60" in result.stderr
    assert "123 -> " not in result.stdout
    assert plugin[0].calls[-1] == ("close",)


def test_scrapmf_diagnostics_are_opt_in(tmp_path, plugin):
    default = _invoke(
        tmp_path, "--include", "posts", "--stop-on-restriction",
        "https://www.tiktok.com/@person",
    )
    assert default.exit_code == 0, default.output
    assert plugin[0].diagnostics_dir is None
    assert not (tmp_path / "dl" / ".diagnostics").exists()

    diag_dir = tmp_path / "chosen-diagnostics"
    explicit = _invoke(
        tmp_path, "--include", "posts", "--diagnostics-dir", str(diag_dir),
        "--stop-on-restriction", "https://www.tiktok.com/@person",
    )
    assert explicit.exit_code == 0, explicit.output
    assert plugin[1].diagnostics_dir == diag_dir


def test_scrapmf_default_rate_limit_and_impersonate_options(tmp_path, plugin):
    result = _invoke(
        tmp_path, "--include", "posts", "--stop-on-restriction",
        "https://www.tiktok.com/@person",
    )
    assert result.exit_code == 0, result.output
    options = plugin[0].options
    assert options["cooldown_ms"] == 8000
    assert options["cooldown_after_100_ms"] == 180000
    assert options["rps"] == 2.0
    assert options["impersonate"] == "chrome"


def test_scrapmf_injected_archive_key_without_path(tmp_path):
    # ScrapMF's threads_archive::inject writes precisely this minimal shape.
    ledger_path = ledger_path_for(tmp_path)
    ledger_path.parent.mkdir(parents=True)
    ledger_path.write_text(
        json.dumps({"post_id": "123", "index": 1}) + "\n", encoding="utf-8"
    )
    ledger = DownloadLedger(ledger_path)
    ledger.load()
    assert ledger.has("123", 1)
    assert ledger.path_for("123", 1) is None

    media = Media(
        id="123", post_id="123", index=1, type="video",
        url="https://v16.tiktokcdn.com/video/123.mp4", ext="mp4",
    )
    media_file = tmp_path / "videos" / "123.mp4"
    media_file.parent.mkdir()
    media_file.write_bytes(b"existing")
    # No network client is required for a ledger hit.
    outcome = download_media(media, tmp_path, ledger=ledger, rate_limit=False)
    assert outcome.status is DownloadStatus.SKIPPED
    assert outcome.path == media_file


def test_parallel_download_queue_is_bounded(tmp_path, plugin, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from tikstractormf import client

    started = Event()
    four_produced = Event()
    release = Event()
    produced = []
    original = client.Tiktokscraper

    class SlowScraper(original):
        def iter_posts(self, username, *, limit=None, concurrency=4):
            for i in range(20):
                produced.append(i)
                if len(produced) == 4:
                    four_produced.set()
                yield self._post(str(i))

        def download(self, media, dest, **kwargs):
            started.set()
            assert release.wait(timeout=5)
            return DownloadOutcome(dest / "videos" / f"{media.id}.mp4", self.status)

    monkeypatch.setattr(client, "Tiktokscraper", SlowScraper)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            _invoke, tmp_path, "--include", "posts", "--download-concurrency", "2",
            "https://www.tiktok.com/@person",
        )
        try:
            assert started.wait(timeout=5)
            assert four_produced.wait(timeout=5)
            assert len(produced) == 4  # two running + at most two queued
        finally:
            release.set()
        result = future.result(timeout=5)
    assert result.exit_code == 0, result.output
    assert len(produced) == 20
