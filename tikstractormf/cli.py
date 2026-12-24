"""gallery-dl / yt-dlp style CLI — entry point: tikstractormf."""

from __future__ import annotations

from pathlib import Path

import typer

from tikstractormf import __version__
from tikstractormf._internal.command.auth import _BrowserCookieError as _BrowserCookieError
from tikstractormf._internal.command.auth import load_cli_cookies
from tikstractormf._internal.command.output import _count as _count
from tikstractormf._internal.command.output import _report_scrape as _report_scrape
from tikstractormf._internal.command.output import console as console
from tikstractormf._internal.command.output import err_console as err_console
from tikstractormf._internal.command.run import _execute_scrape as _execute_scrape
from tikstractormf._internal.command.run import _url_expired as _url_expired
from tikstractormf._internal.command.selection import parse_target, select_content
from tikstractormf.auth import load_netscape_cookies as load_netscape_cookies
from tikstractormf.downloader import DownloadStatus as DownloadStatus
from tikstractormf.downloader import _is_forbidden as _is_forbidden
from tikstractormf.rate_limit import (
    DEFAULT_BATCH_COOLDOWN_MS,
    DEFAULT_BATCH_SIZE,
    DEFAULT_COOLDOWN_MS,
    DEFAULT_RPS,
)

app = typer.Typer(
    add_completion=False,
    help="tikstractormf — TikTok downloader (post_id naming, gallery-dl cookies)",
)
def _version_callback(value: bool) -> None:
    """Print the version and exit.

    Eager and callback-style rather than a plain option in main(): the target
    argument is required, so a plain flag could not run before typer rejected
    the missing argument. A callback with is_eager runs first and exits.
    """
    if value:
        # __version__ is what semantic-release rewrites (version_variables in
        # pyproject.toml), so this can never drift from the released build.
        console.print(f"tikstractormf {__version__}", soft_wrap=True)
        raise typer.Exit()


@app.command()
def main(
    target: str = typer.Argument(..., help="URL https://www.tiktok.com/@user or @username"),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the installed version and exit",
    ),
    cookies: Path | None = typer.Option(
        None, "--cookies", "-c", help="Netscape cookies.txt (gallery-dl compatible)"
    ),
    cookies_from_browser: str | None = typer.Option(
        None,
        "--cookies-from-browser",
        help="brave|chrome|firefox (reads local DB, like gallery-dl)",
    ),
    dest: Path = typer.Option(Path("./dl"), "--dest", "-d", help="Output directory"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Posts limit (default all)"),
    profile_pic_only: bool = typer.Option(False, "--profile-pic-only", help="Profile pic only"),
    stories_only: bool = typer.Option(False, "--stories-only", help="Stories only"),
    photos_only: bool = typer.Option(False, "--photos-only", help="Photos only"),
    videos_only: bool = typer.Option(False, "--videos-only", help="Videos only"),
    audio_only: bool = typer.Option(False, "--audio-only", help="Audio only"),
    with_audio: bool = typer.Option(False, "--with-audio", help="Extract audio from photo posts"),
    include: list[str] | None = typer.Option(
        None, "--include", "-i", help="Content types to fetch: posts, stories, profile. Repeatable."
    ),
    exclude: list[str] | None = typer.Option(
        None, "--exclude", help="Content types to skip: posts, stories, profile."
    ),
    # Chrome impersonation is always on (TikTok WAF blocks plain httpx);
    # --impersonate accepts any curl_cffi target, or an empty value to disable.
    impersonate: str | None = typer.Option(
        "chrome",
        "--impersonate",
        help="TLS impersonation target for curl_cffi (default: chrome)",
    ),
    overwrite: bool = typer.Option(False, "--overwrite", help="Overwrite existing files"),
    no_rate_limit: bool = typer.Option(
        False, "--no-rate-limit", help="Disable anti rate-limit (not recommended)"
    ),
    cooldown: int = typer.Option(
        DEFAULT_COOLDOWN_MS,
        "--cooldown",
        help=f"Cooldown between downloads ms (default {DEFAULT_COOLDOWN_MS})",
    ),
    batch_cooldown: int = typer.Option(
        DEFAULT_BATCH_COOLDOWN_MS,
        "--batch-cooldown",
        help=(
            f"Cooldown after every {DEFAULT_BATCH_SIZE} downloads ms "
            f"(default {DEFAULT_BATCH_COOLDOWN_MS})"
        ),
    ),
    rps: float = typer.Option(
        DEFAULT_RPS, "--rps", help=f"Requests/s for item_list API (default {DEFAULT_RPS:.1f})"
    ),
    concurrency: int = typer.Option(4, "--concurrency", help="Parallel post fetches (default 4)"),
    download_concurrency: int = typer.Option(
        1, "--download-concurrency", help="Parallel downloads (default 1)"
    ),
    diagnostics_dir: Path | None = typer.Option(
        None, "--diagnostics-dir", help="Directory to save 403 diagnostics"
    ),
    skip_on_403: bool = typer.Option(
        False, "--skip-on-403", help="Skip media that returns 403 instead of retrying"
    ),
    retry_failed: str | None = typer.Option(
        None, "--retry-failed", help="Comma-separated media IDs to retry"
    ),
    filename_template: str | None = typer.Option(
        None,
        "--filename-template",
        help="Template filename like gallery-dl: {date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}",
    ),
    directory_template: str | None = typer.Option(
        None,
        "--directory-template",
        help="Template directory, e.g. {scrapmf_root}/{category}/{username}/{subcategory}",
    ),
    archive: bool = typer.Option(
        False,
        "--archive",
        help="Keep a ledger of downloads in <dest>/.archive so re-runs skip them",
    ),
    no_adopt_existing: bool = typer.Option(
        False,
        "--no-adopt-existing",
        help="Do not adopt files already on disk under an older name",
    ),
    get_urls: bool = typer.Option(
        False,
        "--get-urls",
        help="Print the media URLs instead of downloading (dry run)",
    ),
    stop_on_restriction: bool = typer.Option(
        False, "--stop-on-restriction",
        help="Fail closed on site restrictions; no retries or parallel requests",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show progress messages (listing/fetching posts)",
    ),
) -> None:
    """Download TikTok media by post_id."""
    username, post_id, post_kind = parse_target(target)
    if not username:
        console.print("[red]Invalid target. Use @username or URL[/red]")
        raise typer.Exit(1)

    # Validate --impersonate before any work. The check otherwise only runs when the
    # first download builds the client, so a typo surfaced minutes later — or
    # never, on a profile with no media.
    if impersonate:
        from tikstractormf._backend import known_impersonate_targets

        if impersonate not in known_impersonate_targets():
            err_console.print(
                f"[red]unknown --impersonate target: {impersonate!r}[/red]\n"
                f"Valid targets include: "
                f"{', '.join(sorted(known_impersonate_targets())[:8])}"
            )
            raise typer.Exit(1)

    cookies_arg = load_cli_cookies(cookies, cookies_from_browser)

    try:
        selected, warn_precedence = select_content(
            include, exclude, stories_only=stories_only,
            profile_pic_only=profile_pic_only, post_id=post_id,
        )
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    if warn_precedence:
        err_console.print(
            "[yellow]warning — --include takes precedence over "
            "--stories-only/--profile-pic-only[/yellow]",
            soft_wrap=True,
        )
    if not selected:
        err_console.print("[red]content selection is empty after --exclude[/red]")
        raise typer.Exit(1)

    include_posts = "posts" in selected
    include_stories = "stories" in selected
    include_profile = "profile" in selected

    _execute_scrape(
        username=username,
        cookies_arg=cookies_arg,
        dest=dest,
        limit=limit,
        profile_pic_only=profile_pic_only,
        stories_only=stories_only,
        include_posts=include_posts,
        include_stories=include_stories,
        include_profile=include_profile,
        post_id=post_id,
        post_kind=post_kind,
        photos_only=photos_only,
        videos_only=videos_only,
        audio_only=audio_only,
        with_audio=with_audio,
        impersonate=impersonate,
        overwrite=overwrite,
        no_rate_limit=no_rate_limit,
        cooldown=cooldown,
        batch_cooldown=batch_cooldown,
        rps=rps,
        concurrency=concurrency,
        download_concurrency=download_concurrency,
        diagnostics_dir=diagnostics_dir,
        skip_on_403=skip_on_403,
        retry_failed=retry_failed,
        filename_template=filename_template,
        directory_template=directory_template,
        archive=archive,
        no_adopt_existing=no_adopt_existing,
        get_urls=get_urls,
        verbose=verbose,
        stop_on_restriction=stop_on_restriction,
    )


if __name__ == "__main__":
    app()
