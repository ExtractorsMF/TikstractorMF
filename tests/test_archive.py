import json

import httpx

from tikstractormf.archive import DownloadLedger, ledger_path_for, migrate_legacy_ledger
from tikstractormf.client import Tiktokscraper
from tikstractormf.downloader import DownloadStatus, download_media
from tikstractormf.models import Media


def _media():
    return Media(
        id="123", post_id="123", index=1, type="video",
        url="https://v16.tiktokcdn.com/video/123.mp4", ext="mp4",
    )


def _client(payload=b"video"):
    return httpx.Client(transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, content=payload)
    ))


def test_migrate_legacy_ledger_moves_file(tmp_path):
    root = tmp_path / "dl"
    root.mkdir()
    legacy_dir = root / ".tikstractormf"
    legacy_dir.mkdir()
    legacy_file = legacy_dir / "dedup.jsonl"
    legacy_file.write_text('{"post_id": "p1", "index": 1}\n', encoding="utf-8")

    assert migrate_legacy_ledger(root) is True
    target = ledger_path_for(root)
    assert target.exists()
    assert "p1" in target.read_text(encoding="utf-8")


def test_ledger_version_roundtrip(tmp_path):
    path = tmp_path / "dedup.jsonl"
    ledger = DownloadLedger(path)
    ledger.record("p", 1, tmp_path / "f.jpg", version="abc")
    ledger2 = DownloadLedger(path)
    ledger2.load()
    assert ledger2.has("p", 1, "abc")
    assert not ledger2.has("p", 1, "def")
    assert not ledger2.has("p", 1)


def test_ledger_legacy_entry_defaults_empty_version(tmp_path):
    path = tmp_path / "dedup.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"post_id": "p", "index": 1}\n', encoding="utf-8")
    ledger = DownloadLedger(path)
    ledger.load()
    assert ledger.has("p", 1, "")
    assert not ledger.has("p", 1, "abc")


def test_injected_key_without_file_downloads_and_repairs_path(tmp_path):
    path = ledger_path_for(tmp_path)
    path.parent.mkdir()
    path.write_text('{"post_id":"123","index":1}\n', encoding="utf-8")
    ledger = DownloadLedger(path)
    ledger.load()
    with _client() as client:
        outcome = download_media(_media(), tmp_path, ledger=ledger, client=client, rate_limit=False)
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path.read_bytes() == b"video"
    assert ledger.path_for("123", 1) == outcome.path
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["path"] == (
        "videos/123.mp4"
    )


def test_removed_file_is_redownloaded_and_ledger_survives_move(tmp_path):
    root = tmp_path / "old"
    ledger = DownloadLedger(ledger_path_for(root))
    with _client(b"first") as client:
        first = download_media(_media(), root, ledger=ledger, client=client, rate_limit=False)
    assert first.status is DownloadStatus.DOWNLOADED
    moved = tmp_path / "new"
    root.rename(moved)
    restored = DownloadLedger(ledger_path_for(moved))
    restored.load()
    assert restored.path_for("123", 1) == moved / "videos" / "123.mp4"
    with _client(b"second") as client:
        skipped = download_media(_media(), moved, ledger=restored, client=client, rate_limit=False)
        assert skipped.status is DownloadStatus.SKIPPED
        skipped.path.unlink()
        redownloaded = download_media(
            _media(), moved, ledger=restored, client=client, rate_limit=False
        )
    assert redownloaded.status is DownloadStatus.DOWNLOADED
    assert redownloaded.path.read_bytes() == b"second"


def test_legacy_absolute_path_repaired_after_move(tmp_path):
    root = tmp_path / "old"
    media_file = root / "videos" / "123.mp4"
    media_file.parent.mkdir(parents=True)
    media_file.write_bytes(b"original")
    path = ledger_path_for(root)
    path.parent.mkdir()
    path.write_text(
        json.dumps({"post_id": "123", "index": 1, "path": str(media_file)}) + "\n",
        encoding="utf-8",
    )
    moved = tmp_path / "new"
    root.rename(moved)
    ledger = DownloadLedger(ledger_path_for(moved))
    ledger.load()
    with _client() as client:
        outcome = download_media(_media(), moved, ledger=ledger, client=client, rate_limit=False)
    assert outcome.status is DownloadStatus.SKIPPED
    assert outcome.path == moved / "videos" / "123.mp4"
    assert ledger.path_for("123", 1) == outcome.path


def test_stale_part_is_never_adopted(tmp_path):
    folder = tmp_path / "videos"
    folder.mkdir()
    (folder / "123.mp4.part").write_bytes(b"incomplete")
    ledger = DownloadLedger(ledger_path_for(tmp_path))
    with _client() as client:
        outcome = download_media(_media(), tmp_path, ledger=ledger, client=client, rate_limit=False)
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path.name == "123.mp4"
    assert outcome.path.read_bytes() == b"video"


def test_template_archive_uses_scrapmf_root_and_preserves_old_entries(tmp_path):
    root = tmp_path / "dl"
    rendered = root / "person" / "tiktok" / "person" / "posts"
    old_media = rendered / "videos" / "123.mp4"
    old_media.parent.mkdir(parents=True)
    old_media.write_bytes(b"old")
    old_ledger = ledger_path_for(rendered)
    old_ledger.parent.mkdir()
    old_ledger.write_text(
        json.dumps({"post_id": "123", "index": 1, "path": str(old_media)}) + "\n",
        encoding="utf-8",
    )
    root_ledger = ledger_path_for(root)
    root_ledger.parent.mkdir(parents=True)
    root_ledger.write_text('{"post_id":"456","index":1}\n', encoding="utf-8")

    with Tiktokscraper({}, archive=True, archive_root=root, impersonate=None) as scraper:
        ledger = scraper._ledger_for(rendered)
        assert ledger is not None
        assert ledger.path == root_ledger
        assert ledger.has("123", 1) and ledger.has("456", 1)
        assert ledger.path_for("123", 1) == old_media
        assert ledger.path_for("456", 1) is None
    assert old_ledger.exists()  # migration must not destroy the previous record
    entries = [json.loads(line) for line in root_ledger.read_text(encoding="utf-8").splitlines()]
    assert {entry["post_id"] for entry in entries} == {"123", "456"}


def test_template_archive_imports_each_older_media_directory(tmp_path):
    root = tmp_path / "dl"
    with Tiktokscraper({}, archive=True, archive_root=root, impersonate=None) as scraper:
        for name in ("posts", "profile"):
            rendered = root / "person" / name
            media_file = rendered / f"{name}.jpg"
            media_file.parent.mkdir(parents=True)
            media_file.write_bytes(b"old")
            old_ledger = ledger_path_for(rendered)
            old_ledger.parent.mkdir()
            old_ledger.write_text(
                json.dumps({"post_id": name, "index": 1, "path": str(media_file)}) + "\n",
                encoding="utf-8",
            )
            ledger = scraper._ledger_for(rendered)
            assert ledger is not None
            assert ledger.has(name, 1)
        assert ledger.has("posts", 1)
        assert ledger.has("profile", 1)
