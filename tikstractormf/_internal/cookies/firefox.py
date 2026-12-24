"""Read Firefox cookies directly from its local profile database."""

from __future__ import annotations

import configparser
import http.cookiejar
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path


def _profile_from_ini(base: Path, ini: Path) -> Path | None:
    """Pick the profile described by ``profiles.ini``.

    Firefox marks the active profile with ``Default=1``; an older version of
    this loader simply took the first section and could read a stale profile.
    ``IsRelative=0`` means ``Path`` is already absolute.
    """
    try:
        cfg = configparser.ConfigParser()
        cfg.read(str(ini))
    except Exception:
        return None
    fallback: Path | None = None
    for section in cfg.sections():
        if not section.startswith("Profile"):
            continue
        path_val = cfg.get(section, "Path", fallback=None)
        if not path_val:
            continue
        path = Path(path_val).expanduser()
        is_relative = cfg.get(section, "IsRelative", fallback="1").strip() != "0"
        if is_relative and not path.is_absolute():
            path = base / path
        if not (path / "cookies.sqlite").is_file():
            continue
        if cfg.get(section, "Default", fallback="0").strip() == "1":
            return path
        if fallback is None:
            fallback = path
    return fallback


def _find_firefox_profile(home: Path) -> Path | None:
    candidates = [
        home / ".mozilla" / "firefox",
        home / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
        home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
    ]
    for base in candidates:
        if not base.is_dir():
            continue
        ini = base / "profiles.ini"
        if ini.is_file():
            profile = _profile_from_ini(base, ini)
            if profile is not None:
                return profile
        # Fallback: pick the most recent *.default* directory with cookies.sqlite.
        try:
            profiles = sorted(
                (p for p in base.iterdir() if p.is_dir() and (p / "cookies.sqlite").is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except Exception:
            profiles = []
        for p in profiles:
            if "default" in p.name.lower():
                return p
        if profiles:
            return profiles[0]
    return None


def _copy_cookie_db(db_path: Path) -> Path | None:
    """Copy the DB to an atomically created 0600 temp file, or None on failure.

    ``tempfile.mktemp`` + ``shutil.copy2`` used to leave live cookie copies
    world-readable and exposed a symlink race in /tmp. ``mkstemp`` creates the
    destination with 0600 and without a predictable name.
    """
    fd = -1
    tmp: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="tiktok-cookies-", suffix=".sqlite")
        tmp = Path(tmp_name)
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "wb") as dst:
            fd = -1
            with db_path.open("rb") as src:
                shutil.copyfileobj(src, dst)
        return tmp
    except Exception:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return None


def _read_cookie_rows(db_path: Path) -> list[tuple]:
    """Read ``moz_cookies`` through a private copy, falling back to read-only."""
    tmp: Path | None = None
    conn: sqlite3.Connection | None = None
    try:
        tmp = _copy_cookie_db(db_path)
        if tmp is not None:
            try:
                conn = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
            except Exception:
                conn = None
        if conn is None:
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            except Exception:
                return []
        try:
            cur = conn.execute(
                "SELECT name, value, host, path, expiry, isSecure, isHttpOnly "
                "FROM moz_cookies"
            )
            return cur.fetchall()
        except Exception:
            return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _load_firefox_direct(domain: str = "tiktok.com") -> http.cookiejar.CookieJar | None:
    """Read cookies directly from Firefox's SQLite DB.

    Firefox does not encrypt its cookies, so we can read them with the
    built-in sqlite3 module without browser_cookie3. This is more robust
    than browser_cookie3, which sometimes fails to find the profile
    directory (especially on Debian/Fedora with ESR or snap/flatpak).
    """
    profile_dir = _find_firefox_profile(Path.home())
    if profile_dir is None:
        return None

    db_path = profile_dir / "cookies.sqlite"
    if not db_path.is_file():
        return None

    rows = _read_cookie_rows(db_path)

    target = domain.lstrip(".")
    jar = http.cookiejar.CookieJar()
    for name, value, host, path, expiry, is_secure, is_httponly in rows:
        hk = (host or "").lstrip(".")
        if not (hk == target or hk.endswith("." + target) or target.endswith("." + hk)):
            continue
        initial_dot = (host or "").startswith(".")
        expires = expiry if expiry and expiry > 0 else None
        try:
            ck = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=host,
                domain_specified=True,
                domain_initial_dot=initial_dot,
                path=path or "/",
                path_specified=True,
                secure=bool(is_secure),
                expires=expires,
                discard=expires is None,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": ""} if is_httponly else {},
            )
            jar.set_cookie(ck)
        except Exception:
            continue
    return jar
