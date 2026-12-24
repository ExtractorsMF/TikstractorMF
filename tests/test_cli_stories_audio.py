"""CLI filtering regressions for story media audio flags."""

from __future__ import annotations

from typer.testing import CliRunner

from tikstractormf import client
from tikstractormf.api import ScrapeReport
from tikstractormf.cli import app
from tikstractormf.models import Media, Post

IMAGE_URL = "https://p16-sign.tiktokcdn.com/obj/story.jpg"
AUDIO_URL = "https://v16-webapp-prime.us.tiktok.com/audio/story.m4a"


def _story():
    return Post(
        id="7703815281314942217",
        permalink="https://www.tiktok.com/@person",
        username="person",
        media=[
            Media(
                id="7703815281314942217", post_id="7703815281314942217",
                index=1, type="image", url=IMAGE_URL, ext="jpg", story=True,
            ),
            Media(
                id="7703815281314942217_audio", post_id="7703815281314942217",
                index=2, type="audio", url=AUDIO_URL, ext="m4a", story=True,
            ),
        ],
    )


def test_cli_story_audio_obeys_with_audio_flag(tmp_path, monkeypatch):
    instances = []

    class StoryScraper:
        def __init__(self, cookies, **kwargs):
            self.last_report = ScrapeReport()
            self.calls = []
            instances.append(self)

        def iter_stories(self, username, *, limit=None, concurrency=4):
            self.last_report.stories = 1
            yield _story()

        def close(self):
            self.calls.append("close")

    monkeypatch.setattr(client, "Tiktokscraper", StoryScraper)
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    def invoke(*args):
        return CliRunner().invoke(
            app,
            [
                "--cookies", str(cookies), "--dest", str(tmp_path / "dl"),
                "--include", "stories", "--get-urls", *args, "@person",
            ],
        )

    default = invoke()
    assert default.exit_code == 0, default.output
    assert default.stdout.splitlines() == [IMAGE_URL]

    with_audio = invoke("--with-audio")
    assert with_audio.exit_code == 0, with_audio.output
    assert with_audio.stdout.splitlines() == [IMAGE_URL, AUDIO_URL]

    audio_only = invoke("--audio-only")
    assert audio_only.exit_code == 0, audio_only.output
    assert audio_only.stdout.splitlines() == [AUDIO_URL]
    assert all(scraper.calls[-1] == "close" for scraper in instances)
