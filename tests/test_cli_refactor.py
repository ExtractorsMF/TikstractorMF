"""Characterize CLI routing and errors without contacting TikTok."""

import pytest
from typer.testing import CliRunner

from tikstractormf import cli
from tikstractormf._internal.command import output as _cli_output
from tikstractormf._internal.command import run as _cli_run
from tikstractormf._internal.command.selection import parse_target, select_content


@pytest.mark.parametrize(("target", "expected"), [
    ("@person", ("person", None, "video")),
    ("https://www.tiktok.com/@person/video/123?lang=en", ("person", "123", "video")),
    ("https://www.tiktok.com/@person/photo/456", ("person", "456", "photo")),
    ("https://www.tiktok.com/@person/stories", ("person", None, "video")),
])
def test_target_routing_keeps_publication_ids(target, expected):
    assert parse_target(target) == expected


def test_content_selection_preserves_include_and_exclude_precedence():
    selected, warn = select_content(
        ["posts, stories"], ["posts"], stories_only=True,
        profile_pic_only=False, post_id=None,
    )
    assert selected == {"stories"}
    assert warn


def test_cli_entry_keeps_existing_execution_and_output_names():
    assert cli._execute_scrape is _cli_run._execute_scrape
    assert cli._url_expired is _cli_run._url_expired
    assert cli._report_scrape is _cli_output._report_scrape
    assert cli.console is _cli_output.console
    assert cli.err_console is _cli_output.err_console


def test_empty_include_still_warns_before_exiting(tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    result = CliRunner().invoke(
        cli.app,
        [
            "--cookies", str(cookies), "--include", "stories",
            "--profile-pic-only", "--exclude", "stories", "@person",
        ],
    )
    assert result.exit_code == 1
    assert "warning — --include takes precedence" in result.stderr
    assert "content selection is empty after --exclude" in result.stderr
    assert result.stdout == ""
