"""Cache bounds, invalidation, and concurrency for archive adoption lookups."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

from tikstractormf import archive


def _clear_cache():
    with archive._DIR_LISTING_CACHE_LOCK:
        archive._DIR_LISTING_CACHE.clear()


def test_dir_listing_cache_evicts_old_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "_DIR_LISTING_CACHE_MAX", 2)
    _clear_cache()
    dirs = []
    for name in ("one", "two", "three"):
        d = tmp_path / name
        d.mkdir()
        (d / f"{name}.txt").write_text(name, encoding="utf-8")
        dirs.append(d)
    try:
        for d in dirs:
            archive._cached_dir_listing(d)
        assert len(archive._DIR_LISTING_CACHE) == 2
        keys = {str(d.resolve()) for d in dirs}
        assert str(dirs[0].resolve()) not in archive._DIR_LISTING_CACHE
        assert keys - {str(dirs[0].resolve())} == set(archive._DIR_LISTING_CACHE)
        # Accessing an existing entry refreshes it instead of evicting it.
        archive._cached_dir_listing(dirs[1])
        archive._cached_dir_listing(dirs[2])
        assert str(dirs[1].resolve()) in archive._DIR_LISTING_CACHE
    finally:
        _clear_cache()


def test_dir_listing_cache_invalidates_on_mtime(tmp_path):
    _clear_cache()
    d = tmp_path / "media"
    d.mkdir()
    first = d / "a.mp4"
    first.write_bytes(b"a")
    assert [p.name for p in archive._cached_dir_listing(d)] == ["a.mp4"]

    second = d / "b.mp4"
    second.write_bytes(b"b")
    st = d.stat()
    os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert sorted(p.name for p in archive._cached_dir_listing(d)) == [
        "a.mp4", "b.mp4",
    ]


def test_dir_listing_cache_returns_a_copy(tmp_path):
    _clear_cache()
    d = tmp_path / "media"
    d.mkdir()
    (d / "123.mp4").write_bytes(b"video")
    listing = archive._cached_dir_listing(d)
    listing.clear()
    assert [p.name for p in archive._cached_dir_listing(d)] == ["123.mp4"]


def test_dir_listing_cache_handles_concurrent_lookups(tmp_path):
    _clear_cache()
    dirs = []
    for i in range(6):
        d = tmp_path / f"dir{i}"
        d.mkdir()
        (d / f"post{i}.mp4").write_bytes(b"x")
        dirs.append(d)

    def work(index):
        d = dirs[index % len(dirs)]
        listing = archive._cached_dir_listing(d)
        found = archive.find_existing_for_post(d, f"post{index % len(dirs)}", 1)
        return sorted(p.name for p in listing), found

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(work, range(120)))
    assert len(results) == 120
    assert all(listing for listing, _found in results)
    assert all(found is not None for _listing, found in results)
