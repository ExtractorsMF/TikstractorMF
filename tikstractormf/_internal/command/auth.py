"""Load CLI cookies and report actionable errors before network access."""

from __future__ import annotations

import http.cookiejar
from pathlib import Path
from typing import Any

import typer

from tikstractormf._internal.command.output import err_console
from tikstractormf.auth import load_netscape_cookies

try:  # browser_cookie3 is a core dependency; keep the import optional here
    from browser_cookie3 import BrowserCookieError as _BrowserCookieError
except ImportError:  # pragma: no cover

    class _BrowserCookieError(Exception):  # type: ignore[no-redef]
        pass


def load_cli_cookies(cookies: Path | None, cookies_from_browser: str | None) -> Any:
    """Keep cookie validation before any scrape request and preserve CLI errors."""
    try:
        if cookies_from_browser:
            from tikstractormf.auth import load_from_browser

            return load_from_browser(cookies_from_browser)
        if cookies is not None:
            if not cookies.exists():
                err_console.print(f"[red]cookies file not found: {cookies}[/red]")
                raise typer.Exit(1)
            return load_netscape_cookies(cookies)
        err_console.print(
            "[red]--cookies or --cookies-from-browser required "
            "(gallery-dl compatible)[/red]"
        )
        raise typer.Exit(1)
    except typer.Exit:
        raise
    except (
        http.cookiejar.LoadError,
        OSError,
        ValueError,
        # BrowserCookieError subclasses Exception directly; report its own
        # actionable message rather than showing a traceback.
        _BrowserCookieError,
    ) as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    except ImportError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
