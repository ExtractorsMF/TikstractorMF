"""Main facade — import tikstractormf / Tiktokscraper.

Usage:
    from tikstractormf import Tiktokscraper
    scraper = Tiktokscraper(cookies="cookies.txt")
    posts = scraper.get_posts("user", limit=50)
    scraper.download(posts[0].media[0], dest="./dl")
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import httpx

from tikstractormf.api import ScrapeReport, TiktokAPI
from tikstractormf.archive import (
    DownloadLedger,
    ledger_path_for,
    migrate_legacy_ledger,
)
from tikstractormf.auth import load_cookies_dict, load_netscape_cookies
from tikstractormf.downloader import (
    DownloadClaims,
    DownloadOutcome,
    download_media,
    download_profile_pic,
)
from tikstractormf.models import Media, Post, Profile
from tikstractormf.rate_limit import (
    DEFAULT_BATCH_COOLDOWN_MS,
    DEFAULT_BATCH_SIZE,
    DEFAULT_COOLDOWN_MS,
    DEFAULT_RPS,
    BatchCooldownLimiter,
    RateLimitConfig,
)


def _coerce_cookies(cookies: str | Path | dict[str, str] | httpx.Cookies | Any) -> Any:
    """Normalise every accepted ``cookies`` input into a CookieJar.

    A plain dict was previously stored as-is: ``get_csrf_token`` still worked
    through its fallback, but the Playwright path received a mapping where it
    expected Cookie objects and produced an *empty* cookie list, so the DOM
    scraper ran with no session at all. Normalising here means one shape for
    every consumer.
    """
    if isinstance(cookies, dict):
        return load_cookies_dict(cookies, domain=".tiktok.com")
    return cookies


class Tiktokscraper:
    """Public facade over the TikTok API and media downloader.

    Use the documented methods (``get_posts``, ``iter_posts``, ``download``,
    ``refresh_media``, ...) instead of private API attributes. Methods with a
    leading underscore are internal/legacy and may change without notice.
    """

    def __init__(
        self,
        cookies: str | Path | httpx.Cookies | Any,
        *,
        impersonate: str | None = "chrome",
        timeout: float = 15.0,
        rate_limit: bool = True,
        cooldown_ms: int = DEFAULT_COOLDOWN_MS,
        cooldown_after_100_ms: int = DEFAULT_BATCH_COOLDOWN_MS,
        rps: float = DEFAULT_RPS,
        archive: bool = False,
        archive_root: str | Path | None = None,
        diagnostics_dir: str | Path | None = None,
        with_audio: bool = False,
        verbose: bool = False,
        stop_on_restriction: bool = False,
    ):
        if isinstance(cookies, (str, Path)):
            cookies = load_netscape_cookies(cookies)
        cookies = _coerce_cookies(cookies)
        self.cookies = cookies
        # Chrome impersonation by default (TikTok WAF blocks plain httpx).
        # Fall back to no impersonation if curl_cffi is not installed.
        if impersonate == "chrome":
            try:
                import curl_cffi  # noqa: F401
            except ImportError:
                import sys
                print(
                    "tikstractormf: curl_cffi not installed; "
                    "disabling Chrome impersonation. "
                    "Install with: pip install 'tikstractormf[antibot]'",
                    file=sys.stderr,
                )
                impersonate = None
        self.impersonate = impersonate
        # Download ledger, keyed by (post_id, index) so a corrected extension or
        # a different filename template never re-downloads an existing archive.
        self.archive = archive
        self.archive_root = Path(archive_root).expanduser().resolve() if archive_root else None
        self.diagnostics_dir = diagnostics_dir
        self.with_audio = with_audio
        self.verbose = verbose
        self.stop_on_restriction = stop_on_restriction
        self._consecutive_403: list[int] = [0]
        self._ledgers: dict[str, DownloadLedger] = {}
        self._merged_archive_roots: set[str] = set()
        self._download_client: Any = None
        self._claims = DownloadClaims()
        self._state_lock = threading.RLock()

        self.rate_limit = rate_limit
        self.download_limiter = BatchCooldownLimiter(
            cooldown_ms=cooldown_ms if rate_limit else 0,
            batch_size=DEFAULT_BATCH_SIZE,
            batch_cooldown_ms=cooldown_after_100_ms if rate_limit else 0,
            enabled=rate_limit,
        )
        cfg = RateLimitConfig(
            cooldown_ms=cooldown_ms,
            cooldown_after_100_ms=cooldown_after_100_ms,
            rps=rps,
            enabled=rate_limit,
        )
        self.api = TiktokAPI(
            cookies, impersonate=impersonate, timeout=timeout, rate_limit_config=cfg,
            extract_audio=with_audio,
            verbose=verbose,
            stop_on_restriction=stop_on_restriction,
        )

    # --- API delegada ---
    def get_profile(self, username: str) -> Profile:
        return self.api.get_profile(username)

    def get_post(self, username: str, post_id: str, *, kind: str = "video") -> Post | None:
        return self.api.get_post(username, post_id, kind=kind)

    def refresh_media(
        self,
        username: str,
        post_id: str,
        index: int,
        *,
        kind: str = "video",
    ) -> Media | None:
        """Return a fresh Media for ``(post_id, index)`` from the post page.

        Best-effort refresh used after a CDN 403 or expired URL. Keeps the
        underlying API helpers internal so callers do not depend on their
        private storage or signature.
        """
        clean_user = username.lstrip("@").split("/")[0]
        post = self.api._fetch_post_from_page(
            clean_user,
            post_id,
            item=self.api._item_by_id.get(post_id),
            kind=kind,
        )
        if post is None:
            return None
        for media in post.media:
            if media.index == index:
                return media
        return None

    def iter_posts(
        self, username: str, *, limit: int | None = None, exclude_reposts: bool = True,
        concurrency: int = 4,
    ):
        return self.api.iter_posts(
            username, limit=limit, exclude_reposts=exclude_reposts,
            concurrency=concurrency,
        )

    def get_posts(
        self, username: str, *, limit: int | None = None, exclude_reposts: bool = True,
        concurrency: int = 4,
    ) -> list[Post]:
        return list(
            self.iter_posts(
                username, limit=limit, exclude_reposts=exclude_reposts,
                concurrency=concurrency,
            )
        )

    def iter_stories(self, username: str, *, limit: int | None = None, concurrency: int = 4):
        return self.api.iter_stories(username, limit=limit, concurrency=concurrency)

    def get_stories(
        self, username: str, *, limit: int | None = None, concurrency: int = 4
    ) -> list[Post]:
        return list(self.iter_stories(username, limit=limit, concurrency=concurrency))

    @property
    def last_report(self) -> ScrapeReport:
        """Counters for the most recent get_posts() call."""
        return self.api.last_report

    def _get_download_client(self) -> Any:
        """Cliente de descarga reutilizable (lazy).

        Reuse the API client's cookie jar when possible: TikTok refreshes
        ``msToken`` on the item_list response and the CDN signature is bound
        to that fresh value (gallery-dl relies on the same session).
        """
        with self._state_lock:
            if self._download_client is None:
                from tikstractormf.downloader import CDN_HEADERS, _build_download_client

                # download_media scopes the cookie header to each CDN URL; the
                # reusable client deliberately has no global cookie jar.
                self._download_client = _build_download_client(
                    impersonate=self.impersonate, headers=CDN_HEADERS
                )
            return self._download_client

    # --- download ---
    def download(
        self,
        media: Media,
        dest: str | Path,
        *,
        overwrite: bool = False,
        filename_template: str | None = None,
        username: str | None = None,
        date_iso: str | None = None,
        adopt_existing: bool = True,
        diagnostics_dir: str | Path | None = None,
        skip_on_403: bool = False,
    ) -> DownloadOutcome:
        diag = diagnostics_dir if diagnostics_dir is not None else self.diagnostics_dir
        # Use the CookieJar (with rotated msToken captured from item_list).
        cookies = self.cookies
        return download_media(
            media,
            dest,
            client=self._get_download_client(),
            overwrite=overwrite,
            impersonate=self.impersonate,
            limiter=self.download_limiter,
            rate_limit=self.rate_limit,
            filename_template=filename_template,
            username=username,
            date_iso=date_iso,
            ledger=self._ledger_for(dest),
            claims=self._claims,
            adopt_existing=adopt_existing,
            cookies=cookies,
            diagnostics_dir=diag,
            skip_on_403=skip_on_403,
            consecutive_403=self._consecutive_403,
            stop_on_restriction=self.stop_on_restriction,
        )

    def _ledger_for(self, dest: str | Path) -> DownloadLedger | None:
        """Ledger covering ``dest``, or None when archiving is disabled.

        One ledger per destination root — not per photos/ videos/ subdirectory —
        created and loaded on first use. Archiving is opt-in, so without it no
        ledger object is built and no directory is written.
        """
        if not self.archive:
            return None
        with self._state_lock:
            key = str(self.archive_root or Path(dest).expanduser().resolve())
            ledger = self._ledgers.get(key)
            if ledger is None:
                # Carry over a pre-1.1.1 ledger before reading, so renaming the
                # bookkeeping directory does not re-download the whole library.
                migrate_legacy_ledger(key)
                ledger = DownloadLedger(ledger_path_for(key))
                ledger.load()
                self._ledgers[key] = ledger
            old_root = Path(dest).expanduser().resolve()
            if old_root != Path(key) and str(old_root) not in self._merged_archive_roots:
                migrate_legacy_ledger(old_root)
                ledger.merge_from(ledger_path_for(old_root))
                self._merged_archive_roots.add(str(old_root))
            return ledger

    def download_many(
        self,
        medias: list[Media],
        dest: str | Path,
        *,
        overwrite: bool = False,
        filename_template: str | None = None,
        username: str | None = None,
        date_iso: str | None = None,
        concurrency: int = 1,
        download_concurrency: int | None = None,
        diagnostics_dir: str | Path | None = None,
    ) -> list[DownloadOutcome]:
        if download_concurrency is not None:
            concurrency = download_concurrency
        if concurrency is None or concurrency < 1:
            concurrency = 1
        if self.stop_on_restriction:
            concurrency = 1

        def _one(m: Media) -> DownloadOutcome:
            return self.download(
                m,
                dest,
                overwrite=overwrite,
                filename_template=filename_template,
                username=username,
                date_iso=date_iso,
                diagnostics_dir=diagnostics_dir,
            )

        if concurrency <= 1 or len(medias) <= 1:
            out: list[DownloadOutcome] = []
            for m in medias:
                out.append(_one(m))
            return out

        from collections import deque
        from concurrent.futures import Future, ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=concurrency) as ex:
            pending: deque[tuple[int, Future[DownloadOutcome]]] = deque()
            results: list[DownloadOutcome | None] = [None] * len(medias)
            for index, media in enumerate(medias):
                pending.append((index, ex.submit(_one, media)))
                if len(pending) >= concurrency * 2:
                    finished, future = pending.popleft()
                    results[finished] = future.result()
            while pending:
                finished, future = pending.popleft()
                results[finished] = future.result()
            return [outcome for outcome in results if outcome is not None]

    def download_profile_pic(
        self, username: str, dest: str | Path, *, filename_template: str | None = None,
        date_iso: str | None = None, overwrite: bool = False,
        version: str | None = None,
        file_id: str | None = None,
        diagnostics_dir: str | Path | None = None,
        skip_on_403: bool = False,
    ) -> DownloadOutcome:
        profile = self.get_profile(username)
        if not profile.profile_pic_url:
            raise ValueError(f"No profile_pic_url for {username}")
        diag = diagnostics_dir if diagnostics_dir is not None else self.diagnostics_dir
        cookies = self.cookies
        return download_profile_pic(
            profile.profile_pic_url,
            username,
            dest,
            client=self._get_download_client(),
            impersonate=self.impersonate,
            limiter=self.download_limiter,
            rate_limit=self.rate_limit,
            filename_template=filename_template,
            date_iso=date_iso,
            overwrite=overwrite,
            version=version,
            file_id=file_id,
            ledger=self._ledger_for(dest),
            claims=self._claims,
            cookies=cookies,
            diagnostics_dir=diag,
            skip_on_403=skip_on_403,
            consecutive_403=self._consecutive_403,
            stop_on_restriction=self.stop_on_restriction,
        )

    def close(self) -> None:
        if self._download_client is not None:
            try:
                self._download_client.close()
            except Exception:
                pass
            self._download_client = None
        self.api.close()

    def __enter__(self) -> Tiktokscraper:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
