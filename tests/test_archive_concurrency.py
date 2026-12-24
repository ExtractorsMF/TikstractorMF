"""Cross-process safety for archive ledger writes and merges."""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path

import pytest

from tikstractormf.archive import (
    DownloadLedger,
    ledger_path_for,
    merge_template_ledger,
)


def _fork_context():
    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("cross-process ledger test requires fork")
    return multiprocessing.get_context("fork")


def _run_processes(processes):
    for process in processes:
        process.start()
    try:
        for process in processes:
            process.join(timeout=30)
        assert [process.exitcode for process in processes] == [0] * len(processes)
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()


def _record_same_worker(path_str, media_str, barrier):
    ledger = DownloadLedger(path_str)
    ledger.load()
    barrier.wait(timeout=10)
    ledger.record("same", 1, media_str)


def _record_range_worker(path_str, media_dir_str, worker_id, count, barrier):
    ledger = DownloadLedger(path_str)
    ledger.load()
    barrier.wait(timeout=10)
    for index in range(count):
        post_id = f"p{worker_id}-{index}"
        ledger.record(post_id, 1, Path(media_dir_str) / f"{post_id}.mp4")


def _merge_worker(source_str, target_str, barrier, done_event):
    barrier.wait(timeout=10)
    merge_template_ledger(source_str, target_str)
    done_event.set()


def _record_after_merge_worker(path_str, media_str, barrier, done_event):
    ledger = DownloadLedger(path_str)
    ledger.load()
    barrier.wait(timeout=10)
    assert done_event.wait(timeout=10)
    ledger.record("same", 1, media_str)


def _nonempty_lines(path):
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_concurrent_processes_do_not_duplicate_same_record(tmp_path):
    ctx = _fork_context()
    path = ledger_path_for(tmp_path)
    media = tmp_path / "videos" / "same.mp4"
    media.parent.mkdir()
    media.write_bytes(b"x")
    workers = 4
    barrier = ctx.Barrier(workers)
    processes = [
        ctx.Process(
            target=_record_same_worker,
            args=(str(path), str(media), barrier),
        )
        for _ in range(workers)
    ]

    _run_processes(processes)

    lines = _nonempty_lines(path)
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["post_id"] == "same"
    assert entry["index"] == 1
    assert entry["path"] == "videos/same.mp4"


def test_concurrent_processes_preserve_distinct_records(tmp_path):
    ctx = _fork_context()
    path = ledger_path_for(tmp_path)
    media_dir = tmp_path / "videos"
    media_dir.mkdir()
    workers = 4
    per_worker = 5
    barrier = ctx.Barrier(workers)
    processes = [
        ctx.Process(
            target=_record_range_worker,
            args=(str(path), str(media_dir), worker, per_worker, barrier),
        )
        for worker in range(workers)
    ]

    _run_processes(processes)

    entries = [json.loads(line) for line in _nonempty_lines(path)]
    assert len(entries) == workers * per_worker
    expected_ids = {
        f"p{worker}-{index}"
        for worker in range(workers)
        for index in range(per_worker)
    }
    assert {entry["post_id"] for entry in entries} == expected_ids
    assert len({(entry["post_id"], entry["index"]) for entry in entries}) == len(entries)


def test_record_reloads_under_lock_after_another_process_merge(tmp_path):
    ctx = _fork_context()
    target = ledger_path_for(tmp_path)
    media = tmp_path / "videos" / "same.mp4"
    media.parent.mkdir()
    media.write_bytes(b"x")
    source = tmp_path / "old" / "dedup.jsonl"
    source.parent.mkdir()
    source.write_text(
        json.dumps({
            "post_id": "same",
            "index": 1,
            "version": "",
            "path": "videos/same.mp4",
            "t": 1700000000,
        }, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    barrier = ctx.Barrier(2)
    merged = ctx.Event()
    merger = ctx.Process(
        target=_merge_worker,
        args=(str(source), str(target), barrier, merged),
    )
    recorder = ctx.Process(
        target=_record_after_merge_worker,
        args=(str(target), str(media), barrier, merged),
    )

    _run_processes([merger, recorder])

    lines = _nonempty_lines(target)
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["post_id"] == "same"
    assert entry["path"] == "videos/same.mp4"
