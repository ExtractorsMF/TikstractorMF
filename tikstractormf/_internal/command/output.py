"""CLI output and summary counters; stdout remains one line per file."""

from __future__ import annotations

from rich.console import Console

from tikstractormf._internal.scraping.reports import ScrapeReport
from tikstractormf.downloader import DownloadOutcome, DownloadStatus

console = Console()
err_console = Console(stderr=True)


def _count(outcome: DownloadOutcome, report: ScrapeReport) -> None:
    """Tally one media outcome so the summary can tell the truth."""
    if outcome.status is DownloadStatus.DOWNLOADED:
        report.downloaded += 1
    elif outcome.status is DownloadStatus.BLOCKED:
        report.failed += 1
    else:
        report.skipped += 1


def _report_scrape(report: ScrapeReport) -> None:
    """Print what the scrape found to stderr, never to the file-list stdout."""
    parts = [
        f"posts: {report.posts}",
        f"media: {report.media}",
        f"downloaded: {report.downloaded}",
        f"skipped: {report.skipped}",
    ]
    if report.filtered:
        parts.append(f"filtered: {report.filtered}")
    parts.append(f"failed: {report.failed}")
    if report.profile_pic:
        parts.append("profile pic: 1")
    if getattr(report, "stories", 0):
        parts.append(f"stories: {report.stories}")
    if not report.downloaded and report.skipped:
        err_console.print(
            f"note — nothing was downloaded because all {report.skipped} "
            "file(s) were already on disk.",
            soft_wrap=True,
        )
    if report.no_media:
        parts.append(f"without media: {report.no_media}")
    if report.reposts_skipped:
        parts.append(f"reposts excluded: {report.reposts_skipped}")
    if report.unparsed:
        parts.append(f"unparseable: {report.unparsed}")
    err_console.print("summary — " + " | ".join(parts), soft_wrap=True)

    if report.api_error:
        err_console.print(
            f"warning — the API did not respond as expected: {report.api_error}",
            soft_wrap=True,
        )
    if report.truncated:
        err_console.print(
            f"warning — the walk stopped before exhausting the profile "
            f"({report.stop_reason or 'unknown reason'}).",
            soft_wrap=True,
        )
    if report.failed:
        err_console.print(
            f"warning — {report.failed} media item(s) could not be downloaded.",
            soft_wrap=True,
        )
