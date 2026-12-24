"""Run a CLI scrape while keeping Typer arguments and output outside the workflow."""

from __future__ import annotations

import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import parse_qs, urlparse

import typer

from tikstractormf._internal.command.output import _count, _report_scrape, console, err_console
from tikstractormf.api import ScrapeReport
from tikstractormf.downloader import DownloadStatus, _is_forbidden


def _url_expired(url: str) -> bool:
    try:
        qs = parse_qs(urlparse(url).query)
        for key in ("expire", "expires"):
            if key in qs:
                return time.time() > int(qs[key][0])
    except Exception:
        return False
    return False


def _execute_scrape(
    username: str,
    cookies_arg: Any,
    dest: Path,
    limit: int | None,
    profile_pic_only: bool,
    stories_only: bool,
    photos_only: bool,
    videos_only: bool,
    audio_only: bool,
    with_audio: bool,
    impersonate: str | None,
    overwrite: bool,
    no_rate_limit: bool,
    cooldown: int,
    batch_cooldown: int,
    rps: float,
    concurrency: int,
    download_concurrency: int = 3,
    diagnostics_dir: Path | None = None,
    skip_on_403: bool = False,
    retry_failed: str | None = None,
    filename_template: str | None = None,
    directory_template: str | None = None,
    archive: bool = False,
    no_adopt_existing: bool = False,
    get_urls: bool = False,
    verbose: bool = False,
    include_posts: bool = True,
    include_stories: bool = True,
    include_profile: bool = True,
    post_id: str | None = None,
    post_kind: str = "video",
    stop_on_restriction: bool = False,
) -> None:
    from tikstractormf.client import Tiktokscraper
    from tikstractormf.safety import SiteRestriction

    if audio_only:
        with_audio = True
    scraper = Tiktokscraper(
        cookies=cookies_arg,
        impersonate=impersonate,
        rate_limit=not no_rate_limit,
        cooldown_ms=cooldown,
        cooldown_after_100_ms=batch_cooldown,
        rps=rps,
        archive=archive,
        archive_root=dest if archive else None,
        diagnostics_dir=diagnostics_dir,
        with_audio=with_audio,
        verbose=verbose,
        stop_on_restriction=stop_on_restriction,
    )
    adopt_existing = not no_adopt_existing
    final_dest = dest
    if diagnostics_dir is None:
        scraper.diagnostics_dir = final_dest / ".diagnostics"
    if directory_template:
        from tikstractormf.template import render_directory

        subcat = "profile" if profile_pic_only else "posts"
        rendered = render_directory(
            directory_template, username=username, category="tiktok", subcategory=subcat
        )
        if rendered.startswith("/"):
            final_dest = Path(rendered)
        else:
            final_dest = dest / rendered if rendered else dest
        if not rendered.startswith("/"):
            root_dir = dest.expanduser().resolve()
            if not final_dest.resolve().is_relative_to(root_dir):
                err_console.print(
                    f"[red]--directory-template resolves outside --dest: "
                    f"{final_dest.resolve()} (escapes {root_dir})[/red]"
                )
                raise typer.Exit(1)
        if not get_urls:
            final_dest.mkdir(parents=True, exist_ok=True)

    try:
        if profile_pic_only:
            if get_urls:
                profile = scraper.get_profile(username)
                if profile.profile_pic_url:
                    console.print(profile.profile_pic_url, soft_wrap=True)
                return
            try:
                outcome = scraper.download_profile_pic(
                    username, final_dest, filename_template=filename_template,
                    overwrite=overwrite, skip_on_403=skip_on_403,
                )
            except Exception as exc:
                err_console.print(f"[yellow]  profile pic failed: {exc}[/yellow]")
                raise typer.Exit(1) from exc
            if outcome.status is DownloadStatus.BLOCKED:
                err_console.print(f"[yellow]  {username}_profile blocked (403): skipped[/yellow]")
                raise typer.Exit(1)
            if not stop_on_restriction or outcome.status is DownloadStatus.DOWNLOADED:
                console.print(f"[green]profile pic -> {outcome.path}[/green]", soft_wrap=True)
            return
        retry_ids = set()
        if retry_failed:
            for part in retry_failed.split(","):
                part = part.strip()
                if part:
                    retry_ids.add(part)

        report = None
        failed_ids: list[str] = []
        report_lock = Lock()

        def _download_one(post, media):
            nonlocal report
            if report is None:
                report = scraper.last_report
            refreshed = False
            while True:
                try:
                    outcome = scraper.download(
                        media,
                        final_dest,
                        overwrite=overwrite,
                        filename_template=filename_template,
                        username=username,
                        date_iso=post.datetime_iso,
                        adopt_existing=adopt_existing,
                        skip_on_403=skip_on_403,
                    )
                    with report_lock:
                        _count(outcome, report)
                    if outcome.status is DownloadStatus.BLOCKED:
                        err_console.print(
                            f"[yellow]  {media.id} blocked (403): skipped[/yellow]",
                            soft_wrap=True,
                        )
                    elif not stop_on_restriction or outcome.status is DownloadStatus.DOWNLOADED:
                        console.print(f"  {media.id} -> {outcome.path}", soft_wrap=True)
                    break
                except Exception as e:
                    if (
                        not stop_on_restriction
                        and not refreshed
                        and (_is_forbidden(e) or _url_expired(media.url))
                    ):
                        refreshed = True
                        try:
                            fresh_post = scraper.api._fetch_post_from_page(
                                username, media.post_id,
                                item=scraper.api._item_by_id.get(media.post_id),
                                kind=post_kind if post_id else "video",
                            )
                            fresh_media = None
                            if fresh_post is not None:
                                for m in fresh_post.media:
                                    if m.index == media.index:
                                        fresh_media = m
                                        break
                            if fresh_media is not None:
                                media.url = fresh_media.url
                                media.fallback_urls = list(fresh_media.fallback_urls)
                                continue
                        except Exception:
                            pass
                    with report_lock:
                        report.failed += 1
                        failed_ids.append(media.id)
                    err_console.print(f"[yellow]  {media.id} failed: {e}[/yellow]")
                    break

        def _posts_to_download():
            if post_id is None:
                yield from scraper.iter_posts(username, limit=limit, concurrency=concurrency)
                return
            post = scraper.get_post(username, post_id, kind=post_kind)
            if post is None or post.id != post_id:
                err_console.print(f"[red]publication {post_id} not found for @{username}[/red]")
                raise typer.Exit(1)
            scraper.last_report.posts = 1
            scraper.last_report.media = len(post.media)
            yield post

        futures: deque[Future[None]] = deque()
        workers = 1 if stop_on_restriction else max(1, download_concurrency or 1)
        max_pending = workers * 2
        with ThreadPoolExecutor(max_workers=workers) as ex:
            def _schedule_download(post, media):
                if stop_on_restriction:
                    _download_one(post, media)
                    return
                futures.append(ex.submit(_download_one, post, media))
                if len(futures) >= max_pending:
                    futures.popleft().result()

            if include_posts:
                for post in _posts_to_download():
                    if report is None:
                        report = scraper.last_report
                    for media in post.media:
                        if retry_ids and media.id not in retry_ids:
                            continue
                        if photos_only and media.type != "image":
                            report.filtered += 1
                            continue
                        if videos_only and media.type != "video":
                            report.filtered += 1
                            continue
                        if audio_only and media.type != "audio":
                            report.filtered += 1
                            continue
                        if media.type == "audio" and not with_audio:
                            report.filtered += 1
                            continue
                        if get_urls:
                            console.print(media.url, soft_wrap=True)
                            continue
                        _schedule_download(post, media)
            if include_stories:
                for story in scraper.iter_stories(
                    username, limit=limit, concurrency=concurrency
                ):
                    if report is None:
                        report = scraper.last_report
                    for media in story.media:
                        if retry_ids and media.id not in retry_ids:
                            continue
                        if photos_only and media.type != "image":
                            report.filtered += 1
                            continue
                        if videos_only and media.type != "video":
                            report.filtered += 1
                            continue
                        if audio_only and media.type != "audio":
                            report.filtered += 1
                            continue
                        if media.type == "audio" and not with_audio:
                            report.filtered += 1
                            continue
                        if get_urls:
                            console.print(media.url, soft_wrap=True)
                            continue
                        _schedule_download(story, media)
            while futures:
                futures.popleft().result()

        if report is None:
            report = scraper.last_report
        if report is None:
            report = ScrapeReport(limit=limit)

        if include_profile:
            if get_urls:
                try:
                    profile = scraper.get_profile(username)
                    if profile.profile_pic_url:
                        console.print(profile.profile_pic_url, soft_wrap=True)
                except Exception as exc:
                    err_console.print(f"[yellow]  profile pic failed: {exc}[/yellow]")
            else:
                try:
                    profile_dest = final_dest
                    if profile_dest.name in {"photos", "videos", "profile", "posts"}:
                        profile_dest = profile_dest.parent
                    outcome = scraper.download_profile_pic(
                        username, profile_dest, filename_template=filename_template,
                        overwrite=overwrite, skip_on_403=skip_on_403,
                    )
                    if outcome.status is DownloadStatus.BLOCKED:
                        report.failed += 1
                        err_console.print(
                            f"[yellow]  {username}_profile blocked (403): skipped[/yellow]"
                        )
                    else:
                        report.profile_pic = True
                    if outcome.status is not DownloadStatus.BLOCKED and (
                        not stop_on_restriction or outcome.status is DownloadStatus.DOWNLOADED
                    ):
                        console.print(f"  {username}_profile -> {outcome.path}", soft_wrap=True)
                except Exception as exc:
                    report.profile_pic = False
                    report.failed += 1
                    err_console.print(f"[yellow]  profile pic failed: {exc}[/yellow]")

        if failed_ids:
            err_console.print(
                "failed ids: " + ", ".join(failed_ids), soft_wrap=True
            )
        if not get_urls:
            _report_scrape(report)

    except SiteRestriction as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    finally:
        scraper.close()
