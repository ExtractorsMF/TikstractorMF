"""Download ledger — remember what has already been fetched, by post id.

Why this exists
---------------
The only deduplication this tool used to have was ``if out.exists()``: the
*filename* was the key. That is fragile, because the filename is assembled from
three pieces and only one of them is stable::

    {date}__{post_id}__{num}.{extension}
     unstable  STABLE     unstable  unstable

* ``{extension}`` is derived from the URL, and a wrong guess silently renamed
  whole categories of media between releases (a ``.webm`` saved as ``.jpg``, a
  JPEG poster saved as ``.mp4``). Every such fix re-downloaded the user's entire
  history.
* ``{date}`` falls back to *today* when the post date is unknown, so the very
  same post produced a different filename on the next day.

``post_id`` and ``index`` come from the API and do not change while the post
exists, so they make a dependable key. The ledger records them and the
downloader consults it before touching the network.

Storage
-------
Append-only JSONL, one object per completed download::

    {"post_id": "DPxyz", "index": 1, "path": "videos/DPxyz.mp4", "t": 1756000000}

The shape mirrors scrapmf's own archive
(``~/.config/scrapmf/archive/<site>/<account>.jsonl``), so the two can be
unified later. The file lives inside the media directory
(``<dest>/.archive/dedup.jsonl``) so that moving the library moves the record
along with it.
Paths recorded by current versions are relative to the ledger's root, so
moving the whole directory does not invalidate them. Older absolute paths
are still read. ScrapMF may inject records with only ``post_id`` and ``index``;
these are claims to verify on disk, not evidence that a file still exists.

The ledger is opt-in: pass ``--archive`` (or ``archive=True``) to enable it.
Without it nothing is written and no directory is created, so a plain download
leaves no bookkeeping behind. Ledgers written by 1.1.0 and earlier, under
``.tikstractormf/``, are migrated on first use.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

# Hidden directory kept beside the media so it travels with an archive.
LEDGER_DIRNAME = ".archive"
LEDGER_FILENAME = "dedup.jsonl"

# The directory used up to 1.1.0. It is renamed, not deleted: an existing
# library must not re-download itself because the bookkeeping moved.
LEGACY_LEDGER_DIRNAME = ".tikstractormf"


@contextmanager
def _ledger_file_lock(path: Path) -> Iterator[None]:
    """Serialize ledger mutations across processes and threads.

    A sidecar lock file is used because the ledger may not exist yet and legacy
    migration replaces it. ``O_NOFOLLOW`` avoids following a planted symlink.
    """
    lock_path = path.with_name(f"{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _append_jsonl_lines(path: Path, lines: list[str]) -> None:
    """Append complete JSONL lines, separating from a missing trailing newline."""
    payload = "\n".join(lines) + "\n"
    if path.is_file() and path.stat().st_size > 0:
        with path.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                payload = "\n" + payload
    with path.open("a", encoding="utf-8") as fh:
        fh.write(payload)


def _merge_template_ledger_unlocked(source_path: Path, target_path: Path) -> None:
    """Merge source lines into target; caller holds the target file lock."""
    if source_path == target_path or source_path.is_symlink() or not source_path.is_file():
        return
    if target_path.is_symlink():
        return
    existing = (
        set(target_path.read_text(encoding="utf-8").splitlines())
        if target_path.is_file() else set()
    )
    extra = [
        line for line in source_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and line not in existing
    ]
    if not extra:
        return
    target_path.parent.mkdir(parents=True, exist_ok=True)
    _append_jsonl_lines(target_path, extra)
    os.chmod(target_path, 0o600)


def ledger_path_for(dest: str | Path) -> Path:
    """Path of the ledger that covers ``dest``.

    ``dest`` must be the *root* destination, not a ``photos/``/``videos/``
    subdirectory, otherwise one account ends up with several ledgers.
    """
    return Path(dest).expanduser().resolve() / LEDGER_DIRNAME / LEDGER_FILENAME


def migrate_legacy_ledger(dest: str | Path) -> bool:
    """Move a pre-1.1.1 ``.tikstractormf/dedup.jsonl`` to ``.archive/``.

    Returns True when a ledger was migrated. Losing it would make the next run
    treat every already-downloaded file as new, so the rename has to carry the
    history over rather than quietly starting empty.

    The legacy directory is removed only when it is empty afterwards, so
    anything else a future version stored there survives.
    """
    root = Path(dest).expanduser().resolve()
    legacy = root / LEGACY_LEDGER_DIRNAME / LEDGER_FILENAME
    # Rechazar symlinks: un enlace plantado como dedup.jsonl podria redirigir
    # el rename o la lectura fuera del directorio de destino.
    if not legacy.is_file() or legacy.is_symlink():
        return False
    target = ledger_path_for(root)
    if target.is_symlink():
        return False
    try:
        with _ledger_file_lock(target):
            # Another process may have completed the migration while we waited.
            if not legacy.is_file() or legacy.is_symlink() or target.is_symlink():
                return False
            if target.exists():
                # Both present: merge the old lines into the new ledger without
                # racing a concurrent record writer.
                _merge_template_ledger_unlocked(legacy, target)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                legacy.replace(target)
    except OSError:
        return False
    try:
        legacy.parent.rmdir()
    except OSError:
        pass  # not empty: leave it alone rather than delete unknown files
    return True


def merge_template_ledger(source: str | Path, target: str | Path) -> None:
    """Carry an older template-scoped ledger into the destination-root ledger.

    ScrapMF injects and drains the ledger at the CLI's --dest, whereas older
    plugin versions stored it under the rendered --directory-template. Keep
    the old file intact; copying its lines makes an upgrade non-destructive.
    """
    source_path, target_path = Path(source), Path(target)
    if source_path == target_path:
        return
    if source_path.is_symlink() or not source_path.is_file() or target_path.is_symlink():
        return
    try:
        with _ledger_file_lock(target_path):
            _merge_template_ledger_unlocked(source_path, target_path)
    except OSError:
        # The archive is optional; the normal filename check remains available.
        pass


class DownloadLedger:
    """Append-only set of ``(post_id, index)`` pairs already on disk.

    Loading is eager but cheap: the file holds one short line per media item, so
    even a few thousand posts parse in milliseconds. Writes are appended
    immediately so an interrupted run still records what it finished.
    """

    def __init__(self, path: str | Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        # Key is (post_id, index, version). ``version`` defaults to "" so that
        # legacy entries keep loading. An injected key may have no path.
        self._keys: dict[tuple[str, int, str], Path | None] = {}

    @property
    def root(self) -> Path | None:
        return self.path.parent.parent if self.path is not None else None

    # ── reading ─────────────────────────────────────────────────────────────

    def load(self) -> None:
        """Read the ledger into memory. Missing/corrupt lines are skipped."""
        with self._lock:
            self._keys = {}
            if self.path is None or not self.path.exists():
                return
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        key = _entry_key(entry)
                    except Exception:
                        continue  # a torn or hand-edited line must not break a scrape
                    if key is not None:
                        path_str = ""
                        if isinstance(entry, dict):
                            path_str = str(entry.get("path", "") or "")
                        self._keys[key] = Path(path_str) if path_str and path_str != "." else None

    def has(self, post_id: str, index: int, version: str = "") -> bool:
        with self._lock:
            return (post_id, index, version) in self._keys

    def path_for(self, post_id: str, index: int, version: str = "") -> Path | None:
        """Return the recorded path for an entry, if any."""
        with self._lock:
            p = self._keys.get((post_id, index, version))
            if p is None:
                return None
            if not p.is_absolute() and self.root is not None:
                return self.root / p
            return p

    def __len__(self) -> int:
        with self._lock:
            return len(self._keys)

    def merge_from(self, source: str | Path) -> None:
        """Import an older template ledger without racing this ledger's writers."""
        if self.path is None:
            return
        with self._lock:
            try:
                with _ledger_file_lock(self.path):
                    _merge_template_ledger_unlocked(Path(source), self.path)
                    self.load()
                return
            except OSError:
                # The archive is optional; fall back to loading what is there.
                pass
            self.load()

    # ── writing ─────────────────────────────────────────────────────────────

    def record(self, post_id: str, index: int, path: str | Path, version: str = "") -> None:
        """Record a completed file, including repairs to an injected/stale key."""
        if self.path is None:
            return
        with self._lock:
            key = (post_id, index, version)
            new_path = Path(path).expanduser().resolve()
            stored_path = new_path
            if self.root is not None:
                try:
                    stored_path = new_path.relative_to(self.root.resolve())
                except ValueError:
                    pass  # an explicitly absolute directory template may be outside --dest
            try:
                with _ledger_file_lock(self.path):
                    # Refresh under the cross-process lock so another process's
                    # merge/record is not duplicated or missing from _keys.
                    self.load()
                    if key in self._keys and self.path_for(post_id, index, version) == new_path:
                        return
                    entry = {
                        "post_id": post_id,
                        "index": index,
                        "version": version,
                        "path": str(stored_path),
                        "t": int(time.time()),
                    }
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    _append_jsonl_lines(
                        self.path, [json.dumps(entry, ensure_ascii=False)]
                    )
                    os.chmod(self.path, 0o600)
                    self._keys[key] = stored_path
            except OSError:
                # An unwritable ledger must never abort a download: worst case
                # the filename check keeps deduping as it always did.
                pass


def _entry_key(entry: Any) -> tuple[str, int, str] | None:
    if not isinstance(entry, dict):
        return None
    post_id = entry.get("post_id")
    if not isinstance(post_id, str) or not post_id:
        return None
    index = entry.get("index", 1)
    if not isinstance(index, int):
        return None
    version = entry.get("version", "")
    if not isinstance(version, str):
        version = ""
    return (post_id, index, version)


# ── legacy-file adoption ───────────────────────────────────────────────────
#
# When the extension (or any other part of the name) starts being computed
# differently, files already on disk keep the *old* name. The ledger starts
# empty at that point, so the plain existence check misses them. Matching on
# the post id recovers them instead of downloading everything again.


_DIR_LISTING_CACHE_MAX = 64
_DIR_LISTING_CACHE_LOCK = threading.Lock()
_DIR_LISTING_CACHE: OrderedDict[str, tuple[float, tuple[Path, ...]]] = OrderedDict()


def _cached_dir_listing(directory: Path) -> list[Path]:
    try:
        key = str(directory.resolve())
        mtime = directory.stat().st_mtime
    except OSError:
        return []
    with _DIR_LISTING_CACHE_LOCK:
        cached = _DIR_LISTING_CACHE.get(key)
        if cached is not None and cached[0] == mtime:
            _DIR_LISTING_CACHE.move_to_end(key)
            return list(cached[1])
    try:
        entries = tuple(p for p in directory.iterdir() if p.is_file())
    except OSError:
        return []
    with _DIR_LISTING_CACHE_LOCK:
        _DIR_LISTING_CACHE[key] = (mtime, entries)
        _DIR_LISTING_CACHE.move_to_end(key)
        while len(_DIR_LISTING_CACHE) > _DIR_LISTING_CACHE_MAX:
            _DIR_LISTING_CACHE.popitem(last=False)
    return list(entries)


def find_existing_for_post(dest: str | Path, post_id: str, index: int = 1) -> Path | None:
    """Find an already-downloaded file for item ``index`` of ``post_id``.

    Two things must line up, or carousel items overwrite each other's history:

    * a delimiter after the id — end of name, ``.`` or ``_`` — so ``DPxyz123``
      never adopts ``DPxyz1234``, which is a different post;
    * the item number that follows, when the filename carries one. Every item of
      a carousel shares the same ``post_id``; only ``{num}`` distinguishes them.
      Without this check item 2 of a carousel adopts item 1's file and is never
      downloaded at all.

    A file with no number can only belong to item 1: that is a post whose media
    is not part of a carousel, or the ``{post_id}.{ext}`` template.
    """
    directory = Path(dest)
    if not directory.is_dir():
        return None

    numbered: Path | None = None
    plain: Path | None = None
    for candidate in sorted(_cached_dir_listing(directory)):
        name = candidate.name
        if name.endswith(".part"):
            continue
        position = name.find(post_id)
        if position == -1:
            continue
        # El post_id debe ser un identificador completo, no una subcadena de
        # otro nombre (p. ej. "XP1.jpg" no debe adoptarse para post_id "P1").
        if position > 0 and name[position - 1].isalnum():
            continue
        tail = name[position + len(post_id) :]
        if tail[:1] not in ("", ".", "_"):
            continue
        match = re.match(r"^_(\d+)", tail)
        if match:
            if int(match.group(1)) == index and numbered is None:
                numbered = candidate
        elif index == 1 and plain is None:
            plain = candidate

    # An explicitly numbered file is what the current naming scheme produces, so
    # it wins over a bare "{post_id}.{ext}" that also matches item 1.
    return numbered or plain
