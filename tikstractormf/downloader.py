"""Downloader — port of background.js:787-904 with post_id naming.

User rules:
  - media.id = post_id if post has a single media
  - media.id = f"{post_id}_{i}" for carousels (1-index)
  - filename = f"{media.id}.{ext}" (no datetime)
  - profile pic = f"{username}_profile.{ext}"
  - URL validated with isValidMediaUrl (CDN allowlist)
  - filename sanitized
"""

from __future__ import annotations

import errno
import inspect
import os
import random
import threading
import uuid
import weakref
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, cast

import httpx

from tikstractormf._backend import (
    CurlClient,
    StreamClient,
    is_transient_error,
)
from tikstractormf._internal.download.diagnostics import _is_forbidden as _is_forbidden
from tikstractormf._internal.download.diagnostics import _redact_headers as _redact_headers
from tikstractormf._internal.download.diagnostics import (
    _save_403_diagnostic as _save_403_diagnostic,
)
from tikstractormf._internal.download.diagnostics import _status_code as _status_code
from tikstractormf._internal.download.targets import _CDN_HOST_SUFFIXES as _CDN_HOST_SUFFIXES
from tikstractormf._internal.download.targets import CONTENT_DIRS as CONTENT_DIRS
from tikstractormf._internal.download.targets import DownloadClaims as DownloadClaims
from tikstractormf._internal.download.targets import _split_subfolder as _split_subfolder
from tikstractormf._internal.download.targets import is_valid_media_url as is_valid_media_url
from tikstractormf.archive import DownloadLedger, find_existing_for_post
from tikstractormf.auth import cookie_header_for_url
from tikstractormf.models import Media, sanitize_filename, sanitize_media_filename
from tikstractormf.rate_limit import (
    DEFAULT_BATCH_COOLDOWN_MS,
    DEFAULT_BATCH_SIZE,
    DEFAULT_COOLDOWN_MS,
    BatchCooldownLimiter,
)

# Global limiter por defecto (port background.js:16-17). Se puede inyectar otro por llamada.
_default_limiter = BatchCooldownLimiter(
    cooldown_ms=DEFAULT_COOLDOWN_MS,
    batch_size=DEFAULT_BATCH_SIZE,
    batch_cooldown_ms=DEFAULT_BATCH_COOLDOWN_MS,
    jitter=0.2,
    enabled=True,
)

# Adaptive pacing: counter of consecutive 403s so a WAF block triggers a long
# pause instead of hammering the CDN. Defaults to a process-global counter;
# callers (e.g. Tiktokscraper) may pass their own per-instance counter.
_DEFAULT_CONSECUTIVE_403 = [0]


# Serialize publication and ownership recording for a destination. Weak values
# avoid retaining one lock per downloaded filename for the process lifetime.
_finalize_locks: weakref.WeakValueDictionary[Path, Any] = weakref.WeakValueDictionary()
_finalize_locks_guard = threading.Lock()


def _finalize_lock(path: Path) -> Any:
    with _finalize_locks_guard:
        lock = _finalize_locks.get(path)
        if lock is None:
            lock = threading.Lock()
            _finalize_locks[path] = lock
        return lock


def _publish_download(tmp: Path, out: Path, *, overwrite: bool) -> None:
    """Publish a complete transfer; the caller holds the destination lock."""
    if overwrite:
        tmp.replace(out)
        return
    try:
        # Same-directory hard link is atomic and fails if out already exists.
        os.link(tmp, out)
    except OSError as exc:
        if exc.errno not in (errno.ENOSYS, errno.ENOTSUP, errno.EPERM):
            raise
        # Filesystems such as FAT do not allow hard links. Preserve the old
        # atomic rename on those volumes, serialized within this process.
        if out.exists():
            raise FileExistsError(f"download target already exists: {out}") from exc
        tmp.replace(out)
    else:
        tmp.unlink()


# Browser-like headers: video endpoints (/v/t65.*) reject python-httpx UA with 403.
CDN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.tiktok.com/",
    "Origin": "https://www.tiktok.com",
    "Sec-Ch-Ua": '"Chromium";v="131", "Not_A Brand";v="24"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "video",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "cross-site",
}


# Retry policy for transient network errors (DNS resolution flaps, timeouts,
# CDN hiccups). Extra attempts give the resolver/network time to recover.
_DOWNLOAD_ATTEMPTS = 3
_DOWNLOAD_BACKOFF_S = (2.0, 5.0)

# Generous CDN timeouts: slow-yet-active transfers stay alive (read timeout is
# per-chunk, not total) and DNS/TLS setup gets breathing room on bad networks.
_CDN_TIMEOUT = httpx.Timeout(connect=15.0, read=45.0, write=45.0, pool=30.0)

# curl_cffi takes (connect, total): the second value bounds the whole transfer,
# so it must be well above the per-chunk httpx read budget or big videos on slow
# links get cut mid-download.
_CDN_CURL_TIMEOUT = (15.0, 900.0)


def _build_download_client(
    *, impersonate: str | None, headers: dict[str, str]
) -> StreamClient:
    """Create the CDN client: Chrome impersonation when asked, else httpx."""
    merged = dict(headers)
    # Cookies are scoped per request in download_media. Do not put a global
    # Cookie header on a reusable client: media URLs can use different CDNs.
    merged.pop("Cookie", None)
    if impersonate:
        return CurlClient(
            impersonate=impersonate,
            cookies=None,
            headers=merged,
            connect_timeout=_CDN_CURL_TIMEOUT[0],
            total_timeout=_CDN_CURL_TIMEOUT[1],
        )
    return httpx.Client(
        cookies=None, follow_redirects=True, timeout=_CDN_TIMEOUT, http2=True, headers=merged
    )


def _stream_supports_follow_redirects(stream: Any) -> bool:
    """Whether an injected stream callable accepts ``follow_redirects``."""
    try:
        parameters = inspect.signature(stream).parameters.values()
    except (TypeError, ValueError):
        return False
    for parameter in parameters:
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            return True
        if (
            parameter.name == "follow_redirects"
            and parameter.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        ):
            return True
    return False


def _open_stream(
    client: StreamClient,
    url: str,
    headers: dict[str, str],
    *,
    follow_redirects: bool | None = None,
) -> Any:
    stream = cast(Any, client.stream)
    if follow_redirects is not None and _stream_supports_follow_redirects(stream):
        return stream("GET", url, headers=headers, follow_redirects=follow_redirects)
    return stream("GET", url, headers=headers)


class DownloadStatus(str, Enum):
    """Whether a media call actually fetched bytes.

    download_media used to return a bare Path from every branch, so a file the
    ledger already knew about was indistinguishable from a fresh download: the
    CLI announced both as "downloaded" and any summary built on it would have
    been fiction.
    """

    DOWNLOADED = "downloaded"
    SKIPPED = "skipped"  # the ledger already had this (post_id, index)
    ADOPTED = "adopted"  # found on disk under another name
    BLOCKED = "blocked"  # skipped because the CDN returned 403 (WAF/rate limit)


@dataclass(frozen=True)
class DownloadOutcome:
    """Result of one media download: where it ended up, and how it got there."""

    path: Path
    status: DownloadStatus


def _referer_for(media: Media, username: str | None) -> str:
    user = (username or "").lstrip("@").split("/")[0]
    if media.id.endswith("_profile") or media.post_id.endswith("_profile"):
        if user:
            return f"https://www.tiktok.com/@{user}"
        return "https://www.tiktok.com/"
    if user and media.post_id and not media.post_id.endswith("_profile"):
        return f"https://www.tiktok.com/@{user}/video/{media.post_id}"
    return "https://www.tiktok.com/"


def download_media(
    media: Media,
    dest: str | Path,
    *,
    client: StreamClient | None = None,
    impersonate: str | None = None,
    overwrite: bool = False,
    limiter: BatchCooldownLimiter | None = None,
    rate_limit: bool = True,
    filename_template: str | None = None,
    username: str | None = None,
    date_iso: str | None = None,
    version: str | None = None,
    file_id: str | None = None,
    ledger: DownloadLedger | None = None,
    claims: DownloadClaims | None = None,
    adopt_existing: bool = True,
    headers: dict[str, str] | None = None,
    cookies: Any = None,
    diagnostics_dir: str | Path | None = None,
    skip_on_403: bool = False,
    consecutive_403: list[int] | None = None,
    stop_on_restriction: bool = False,
) -> DownloadOutcome:
    """Download a Media to dest.

    Returns where it landed plus whether bytes were actually fetched: a media
    the ledger already knew about returns SKIPPED, not DOWNLOADED.

    Applies anti rate-limit if ``rate_limit=True``. When ``filename_template`` is
    given it generates the filename (gallery-dl style).

    Skipping happens at three levels, cheapest first:

    1. ``(post_id, index)`` already in ``ledger`` and its recorded file exists —
       immune to filename changes (a different template or date);
    2. the exact destination file exists — records it in the ledger;
    3. with ``adopt_existing``, a file for the same ``post_id`` under a different
       name is adopted — this is what saves a historical archive from being
       re-downloaded when the naming scheme is corrected.

    Levels 2 and 3 also verify pathless keys injected by ScrapMF and repair
    stale entries from earlier versions. If no file exists, download again.
    ``overwrite`` bypasses all three.
    """
    if not is_valid_media_url(media.url):
        raise ValueError(f"invalid download URL: {media.url}")

    root = Path(dest).expanduser().resolve()
    # Split photos/videos/profile only when dest is not already one of them.
    # The ledger key is derived from `root`, BEFORE the split, so one account
    # keeps a single ledger instead of one per media type.
    subfolder = _split_subfolder(media, root)
    dest = root / subfolder if subfolder else root
    dest.mkdir(parents=True, exist_ok=True)

    _version = version or ""
    _file_id = file_id or ""
    if filename_template:
        # Apply the user template verbatim, including {date}, for every media type
        # (profile pics included). Profile pics have no real post date, so {date}
        # falls back to "now" in render_filename; that is the caller's choice.
        filename = media.filename(
            template=filename_template, username=username, date_iso=date_iso,
            version=_version, file_id=_file_id,
        )
    else:
        filename = media.filename()
    filename = sanitize_media_filename(filename)
    out = dest / filename

    key = (media.post_id, media.index, _version)
    if claims is not None and not overwrite:
        claims.check(out, key)
    if not overwrite:
        # 1. the ledger knows about it under any name
        known = ledger is not None and ledger.has(media.post_id, media.index, _version)
        if known and ledger is not None:
            recorded = ledger.path_for(media.post_id, media.index, _version)
            if recorded is not None and recorded.is_file():
                if claims is not None:
                    claims.record(recorded, key)
                return DownloadOutcome(recorded, DownloadStatus.SKIPPED)
        # 2. the exact file is already there -> adopt it into the ledger
        if out.is_file():
            if claims is not None:
                claims.record(out, key)
            if ledger is not None:
                ledger.record(media.post_id, media.index, out, _version)
            return DownloadOutcome(
                out, DownloadStatus.SKIPPED if known else DownloadStatus.ADOPTED,
            )
        # 3. the same post under a *different* name (extension fix, template
        #    change, date rollover). The ledger starts empty on the first run
        #    after such a change, so without this the whole archive re-downloads.
        if adopt_existing and ledger is not None:
            adopted = find_existing_for_post(dest, media.post_id, media.index)
            if adopted is not None:
                if claims is not None:
                    claims.record(adopted, key)
                ledger.record(media.post_id, media.index, adopted, _version)
                return DownloadOutcome(
                    adopted, DownloadStatus.SKIPPED if known else DownloadStatus.ADOPTED
                )

    # Anti rate-limit: wait cooldown before downloading (port background.js:789-792)
    use_limiter = limiter if limiter is not None else _default_limiter
    # allow disabling globally
    should_wait = rate_limit and use_limiter.enabled
    if should_wait:
        use_limiter.wait()

    close_client = False
    if client is None:
        client = _build_download_client(
            impersonate=impersonate, headers=CDN_HEADERS
        )
        close_client = True

    # Retry loop for transient network errors; writes go to a .part temp file
    # so a failed attempt never leaves a truncated media at the final path.
    # 403 from Akamai is also retried (short backoff) instead of aborting.
    import sys
    import time as _time

    # A unique temporary name prevents parallel calls (or separate processes)
    # from writing, truncating or deleting each other's in-flight transfer.
    tmp = out.with_name(f"{out.name}.{uuid.uuid4().hex}.part")
    last_exc: BaseException | None = None
    urls_to_try = [media.url] + [
        u
        for u in getattr(media, "fallback_urls", []) or []
        if u and u != media.url and is_valid_media_url(u)
    ]
    if stop_on_restriction:
        urls_to_try = [media.url]
    saved_403_for_media = False
    counter = consecutive_403 if consecutive_403 is not None else _DEFAULT_CONSECUTIVE_403
    try:
        for url_idx, download_url in enumerate(urls_to_try):
            for attempt in range(1, (1 if stop_on_restriction else _DOWNLOAD_ATTEMPTS) + 1):
                # Build per-request headers: CDN defaults + specific Referer +
                # caller overrides. Cookies are sent both by the client jar and
                # as a raw Cookie header (gallery-dl style) when available.
                req_headers = dict(CDN_HEADERS)
                if attempt == 1:
                    req_headers["Referer"] = _referer_for(media, username)
                else:
                    req_headers["Referer"] = "https://www.tiktok.com/"
                if headers:
                    req_headers.update(headers)
                for header_name in list(req_headers):
                    if header_name.lower() == "cookie":
                        req_headers.pop(header_name)
                cookie_str = cookie_header_for_url(
                    cookies, download_url, forward_tiktok_cdn_tokens=True
                )
                if cookie_str:
                    req_headers["Cookie"] = cookie_str
                try:
                    with _open_stream(
                        client,
                        download_url,
                        req_headers,
                        follow_redirects=False if stop_on_restriction else None,
                    ) as r:
                        if stop_on_restriction:
                            from tikstractormf.safety import check_response

                            check_response(r, media=True)
                        if r.status_code >= 400:
                            try:
                                r.read()
                            except Exception:
                                pass
                        r.raise_for_status()
                        with tmp.open("wb") as f:
                            for chunk in r.iter_bytes(chunk_size=8192):
                                f.write(chunk)
                    with _finalize_lock(out):
                        _publish_download(tmp, out, overwrite=overwrite)
                        if claims is not None:
                            claims.record(out, key, overwrite=overwrite)
                        if ledger is not None:
                            ledger.record(media.post_id, media.index, out, _version)
                    # Reset the consecutive-403 counter on success.
                    counter[0] = 0
                    # El cooldown de lote se cuenta solo tras una descarga exitosa.
                    if hasattr(use_limiter, "increment"):
                        use_limiter.increment()
                    return DownloadOutcome(out, DownloadStatus.DOWNLOADED)
                except Exception as e:
                    last_exc = e
                    tmp.unlink(missing_ok=True)
                    if isinstance(e, FileExistsError) and out.is_file():
                        recorded = (
                            ledger.path_for(media.post_id, media.index, _version)
                            if ledger is not None else None
                        )
                        if recorded == out or (claims is not None and claims.owns(out, key)):
                            if claims is not None:
                                claims.record(out, key)
                            return DownloadOutcome(out, DownloadStatus.SKIPPED)
                    if stop_on_restriction:
                        raise
                    retryable = is_transient_error(e) or _is_forbidden(e)
                    # Persist the first 403 for diagnosis.
                    if _is_forbidden(e) and not saved_403_for_media and diagnostics_dir is not None:
                        saved_403_for_media = True
                        resp_obj = getattr(e, "response", None)
                        _save_403_diagnostic(
                            Path(diagnostics_dir),
                            media=media,
                            url=download_url,
                            request_headers=req_headers,
                            response=resp_obj,
                            exc=e,
                        )
                    if _is_forbidden(e):
                        counter[0] += 1
                        if skip_on_403:
                            tmp.unlink(missing_ok=True)
                            return DownloadOutcome(out, DownloadStatus.BLOCKED)
                        if counter[0] >= 3:
                            print(
                                "  3+ consecutive 403s; pausing 60s...",
                                file=sys.stderr, flush=True,
                            )
                            _time.sleep(60.0)
                    if attempt < _DOWNLOAD_ATTEMPTS and retryable:
                        if _is_forbidden(e):
                            wait_s = random.uniform(15.0, 30.0)
                        else:
                            wait_s = _DOWNLOAD_BACKOFF_S[
                                min(attempt - 1, len(_DOWNLOAD_BACKOFF_S) - 1)
                            ]
                        print(
                            f"  {media.id} retrying ({attempt}/{_DOWNLOAD_ATTEMPTS - 1}) after "
                            f"{wait_s:.0f}s: {e}",
                            file=sys.stderr,
                            flush=True,
                        )
                        _time.sleep(wait_s)
                        continue
                    break
            if url_idx < len(urls_to_try) - 1:
                print(
                    f"  {media.id} trying fallback URL...",
                    file=sys.stderr,
                    flush=True,
                )
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("download loop exited without result") from last_exc
    finally:
        tmp.unlink(missing_ok=True)
        if close_client:
            client.close()


def download_profile_pic(
    url: str,
    username: str,
    dest: str | Path,
    *,
    client: StreamClient | None = None,
    impersonate: str | None = None,
    limiter: BatchCooldownLimiter | None = None,
    rate_limit: bool = True,
    filename_template: str | None = None,
    date_iso: str | None = None,
    overwrite: bool = False,
    version: str | None = None,
    file_id: str | None = None,
    ledger: DownloadLedger | None = None,
    claims: DownloadClaims | None = None,
    adopt_existing: bool = True,
    headers: dict[str, str] | None = None,
    cookies: Any = None,
    diagnostics_dir: str | Path | None = None,
    skip_on_403: bool = False,
    consecutive_403: list[int] | None = None,
    stop_on_restriction: bool = False,
) -> DownloadOutcome:
    """Download profile pic with id f"{username}_profile"."""
    import hashlib
    from urllib.parse import urlparse

    from tikstractormf._parsing import _guess_ext
    from tikstractormf.models import Media

    ext = _guess_ext(url)
    media = Media(
        id=f"{sanitize_filename(username)}_profile",
        post_id=f"{sanitize_filename(username)}_profile",
        index=1,
        type="image",
        url=url,
        ext=ext,
    )
    # Derive a stable version from the URL path (ignores expire/signature query).
    if version is None:
        stable = urlparse(url).path
        version = hashlib.sha256(stable.encode("utf-8")).hexdigest()[:12] if stable else ""
    # Derive a human-friendly file_id from the last path segment, falling back to
    # the version hash when the segment is empty or unusable.
    if file_id is None:
        stable = urlparse(url).path
        base = stable.rsplit("/", 1)[-1] if stable else ""
        candidate = sanitize_filename(base)
        if not candidate or len(candidate) > 60:
            candidate = version or ""
        file_id = candidate
    media.file_id = file_id or ""
    # Force a unique default name per avatar (gallery-dl style: {user}_{file_id}).
    effective_template = filename_template
    if not effective_template and file_id:
        effective_template = "{username}_{file_id}.{extension}"
    # Disable adoption for avatars: adopting an old file would mask a new version.
    adopt_existing = False
    if effective_template:
        return download_media(
            media, dest, client=client, impersonate=impersonate, limiter=limiter,
            rate_limit=rate_limit, filename_template=effective_template, username=username,
            date_iso=date_iso, version=version, file_id=file_id, overwrite=overwrite,
            ledger=ledger, adopt_existing=adopt_existing, headers=headers, cookies=cookies,
            claims=claims,
            diagnostics_dir=diagnostics_dir, skip_on_403=skip_on_403,
            consecutive_403=consecutive_403,
            stop_on_restriction=stop_on_restriction,
        )
    return download_media(
        media, dest, client=client, impersonate=impersonate, limiter=limiter,
        rate_limit=rate_limit, username=username, date_iso=date_iso, version=version,
        file_id=file_id, overwrite=overwrite, ledger=ledger,
        claims=claims,
        adopt_existing=adopt_existing, headers=headers, cookies=cookies,
        diagnostics_dir=diagnostics_dir, skip_on_403=skip_on_403,
        consecutive_403=consecutive_403,
        stop_on_restriction=stop_on_restriction,
    )
