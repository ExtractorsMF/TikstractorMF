"""Offline concurrency regressions for the downloader and API pacing."""

import errno
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock

import httpx
import pytest

from tikstractormf.client import Tiktokscraper
from tikstractormf.downloader import DownloadClaims, DownloadStatus, download_media
from tikstractormf.models import Media
from tikstractormf.rate_limit import ApiRateLimiter, BatchCooldownLimiter


def test_parallel_filename_collision_preserves_first_file(tmp_path):
    barrier = Barrier(2, timeout=5)
    def handler(request):
        barrier.wait()
        return httpx.Response(200, content=request.url.path.encode())

    first = Media(
        id="101", post_id="101", index=1, type="video",
        url="https://v16.tiktokcdn.com/101.mp4", ext="mp4",
    )
    second = Media(
        id="202", post_id="202", index=1, type="video",
        url="https://v16.tiktokcdn.com/202.mp4", ext="mp4",
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    download_media, media, tmp_path, client=client, rate_limit=False,
                    filename_template="same.mp4",
                )
                for media in (first, second)
            ]
            results = []
            for future in futures:
                try:
                    results.append(future.result())
                except FileExistsError:
                    results.append(None)

    assert sum(outcome is not None for outcome in results) == 1
    assert next(outcome for outcome in results if outcome).status is DownloadStatus.DOWNLOADED
    assert (tmp_path / "videos" / "same.mp4").read_bytes() in {b"/101.mp4", b"/202.mp4"}
    assert list(tmp_path.rglob("*.part")) == []


def test_parallel_same_media_returns_one_download_and_one_skip(tmp_path):
    barrier = Barrier(2, timeout=5)
    claims = DownloadClaims()

    def handler(_request):
        barrier.wait()
        return httpx.Response(200, content=b"same video")

    media = Media(
        id="101", post_id="101", index=1, type="video",
        url="https://v16.tiktokcdn.com/101.mp4", ext="mp4",
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    download_media, media, tmp_path, client=client,
                    claims=claims, rate_limit=False,
                )
                for _ in range(2)
            ]
            outcomes = [future.result() for future in futures]
    assert {outcome.status for outcome in outcomes} == {
        DownloadStatus.DOWNLOADED, DownloadStatus.SKIPPED,
    }
    assert (tmp_path / "videos" / "101.mp4").read_bytes() == b"same video"
    assert list(tmp_path.rglob("*.part")) == []


def test_filesystem_without_hardlinks_keeps_atomic_rename(tmp_path, monkeypatch):
    def unsupported(_src, _dst):
        raise OSError(errno.ENOTSUP, "hard links unavailable")

    monkeypatch.setattr("tikstractormf.downloader.os.link", unsupported)
    media = Media(
        id="101", post_id="101", index=1, type="video",
        url="https://v16.tiktokcdn.com/101.mp4", ext="mp4",
    )
    with httpx.Client(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, content=b"complete")
    )) as client:
        outcome = download_media(media, tmp_path, client=client, rate_limit=False)
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path.read_bytes() == b"complete"
    assert list(tmp_path.rglob("*.part")) == []


@pytest.mark.parametrize("archive", [False, True])
def test_facade_does_not_adopt_colliding_template_filename(tmp_path, archive):
    medias = [
        Media(
            id=post_id, post_id=post_id, index=1, type="video",
            url=f"https://v16.tiktokcdn.com/{post_id}.mp4", ext="mp4",
        )
        for post_id in ("101", "202")
    ]
    with Tiktokscraper({}, impersonate=None, rate_limit=False, archive=archive) as scraper:
        scraper._download_client = httpx.Client(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=req.url.path.encode())
        ))
        first = scraper.download(medias[0], tmp_path, filename_template="same.mp4")
        with pytest.raises(FileExistsError, match="belongs to another media item"):
            scraper.download(medias[1], tmp_path, filename_template="same.mp4")
        assert first.path.read_bytes() == b"/101.mp4"
        if archive:
            ledger = scraper._ledger_for(tmp_path)
            assert ledger is not None
            assert ledger.has("101", 1)
            assert not ledger.has("202", 1)


def test_download_many_preserves_result_order_with_bounded_pending(tmp_path):
    medias = [
        Media(
            id=str(i), post_id=str(i), index=1, type="video",
            url=f"https://v16.tiktokcdn.com/{i}.mp4", ext="mp4",
        )
        for i in range(8)
    ]
    with Tiktokscraper({}, impersonate=None, rate_limit=False) as scraper:
        scraper._download_client = httpx.Client(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=req.url.path.encode())
        ))
        outcomes = scraper.download_many(medias, tmp_path, concurrency=3)
    assert [outcome.path.name for outcome in outcomes] == [f"{i}.mp4" for i in range(8)]
    assert all(outcome.status is DownloadStatus.DOWNLOADED for outcome in outcomes)


@pytest.mark.parametrize("limiter", [
    BatchCooldownLimiter(cooldown_ms=1000, jitter=0),
    ApiRateLimiter(rps=1),
])
def test_rate_limiters_space_parallel_calls(limiter, monkeypatch):
    clock = [0.0]
    clock_lock = Lock()

    def monotonic():
        with clock_lock:
            return clock[0]

    def sleep(seconds):
        with clock_lock:
            clock[0] += seconds

    monkeypatch.setattr("tikstractormf.rate_limit.time.monotonic", monotonic)
    monkeypatch.setattr("tikstractormf.rate_limit.time.sleep", sleep)
    starts = []

    def wait():
        limiter.wait()
        starts.append(monotonic())

    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(lambda _: wait(), range(3)))
    assert sorted(starts) == [0.0, 1.0, 2.0]
