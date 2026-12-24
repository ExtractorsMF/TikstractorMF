"""Security and cleanup regressions for direct Firefox cookie reads."""

from __future__ import annotations

import os
import sqlite3

from tikstractormf._internal.cookies import firefox


def _write_cookie_db(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE moz_cookies ("
        "name TEXT, value TEXT, host TEXT, path TEXT, "
        "expiry INTEGER, isSecure INTEGER, isHttpOnly INTEGER)"
    )
    conn.executemany("INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def _profile(home, name, rows):
    profile = home / ".mozilla" / "firefox" / name
    _write_cookie_db(profile / "cookies.sqlite", rows)
    return profile


def _redirect_temp_files(monkeypatch, tmp_path):
    """Send mkstemp copies into a test directory and record their names."""
    temp_root = tmp_path / "temp-cookie-copies"
    temp_root.mkdir()
    created = []
    real_mkstemp = firefox.tempfile.mkstemp

    def fake_mkstemp(*args, **kwargs):
        kwargs["dir"] = str(temp_root)
        fd, name = real_mkstemp(*args, **kwargs)
        created.append(name)
        return fd, name

    monkeypatch.setattr(firefox.tempfile, "mkstemp", fake_mkstemp)
    return temp_root, created


def test_firefox_copy_is_private_and_removed_after_load(tmp_path, monkeypatch):
    home = tmp_path / "home"
    base = home / ".mozilla" / "firefox"
    _profile(home, "abc.default", [
        ("sessionid", "wanted", ".tiktok.com", "/", 2_000_000_000, 1, 1),
        ("sessionid", "other", ".instagram.com", "/", 2_000_000_000, 1, 1),
    ])
    stale = _profile(home, "zzz.default-release", [
        ("sessionid", "stale", ".tiktok.com", "/", 2_000_000_000, 1, 1),
    ])
    # Make the non-default profile newer: profiles.ini still has to win.
    os.utime(stale / "cookies.sqlite", (3_000_000_000, 3_000_000_000))
    base.mkdir(parents=True, exist_ok=True)
    (base / "profiles.ini").write_text(
        "[Profile0]\n"
        "Name=default\n"
        "IsRelative=1\n"
        "Path=abc.default\n"
        "Default=1\n"
        "[Profile1]\n"
        "Name=other\n"
        "IsRelative=1\n"
        "Path=zzz.default-release\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(firefox.Path, "home", classmethod(lambda cls: home))
    temp_root, created = _redirect_temp_files(monkeypatch, tmp_path)
    chmod_modes = []
    real_chmod = os.chmod

    def record_chmod(path, mode):
        chmod_modes.append((str(path), mode))
        return real_chmod(path, mode)

    monkeypatch.setattr(firefox.os, "chmod", record_chmod)

    jar = firefox._load_firefox_direct("tiktok.com")

    assert jar is not None
    values = {(c.name, c.domain): c.value for c in jar}
    assert values[("sessionid", ".tiktok.com")] == "wanted"
    assert all(c.domain != ".instagram.com" for c in jar)
    assert created, "expected a private temporary copy to be created"
    assert all(not os.path.exists(path) for path in created)
    assert ("temp-cookie-copies" in created[0])
    assert chmod_modes and chmod_modes[0][1] == 0o600
    assert list(temp_root.iterdir()) == []


def test_firefox_profiles_ini_absolute_path(tmp_path, monkeypatch):
    home = tmp_path / "home"
    base = home / ".mozilla" / "firefox"
    absolute_profile = tmp_path / "outside" / "absolute.default"
    _write_cookie_db(absolute_profile / "cookies.sqlite", [
        ("sessionid", "absolute", ".tiktok.com", "/", 2_000_000_000, 1, 1),
    ])
    base.mkdir(parents=True)
    (base / "profiles.ini").write_text(
        "[Profile0]\n"
        "Name=absolute\n"
        "IsRelative=0\n"
        f"Path={absolute_profile}\n"
        "Default=1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(firefox.Path, "home", classmethod(lambda cls: home))

    assert firefox._find_firefox_profile(home) == absolute_profile


def test_firefox_temp_copy_removed_when_all_connects_fail(tmp_path, monkeypatch):
    home = tmp_path / "home"
    profile = _profile(home, "abc.default", [
        ("sessionid", "value", ".tiktok.com", "/", 2_000_000_000, 1, 1),
    ])
    temp_root, created = _redirect_temp_files(monkeypatch, tmp_path)

    def fail_connect(*_args, **_kwargs):
        raise sqlite3.OperationalError("database unavailable")

    monkeypatch.setattr(firefox.sqlite3, "connect", fail_connect)

    assert firefox._read_cookie_rows(profile / "cookies.sqlite") == []
    assert created
    assert list(temp_root.iterdir()) == []


def test_firefox_temp_copy_removed_after_readonly_fallback(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _profile(home, "abc.default", [
        ("sessionid", "fallback", ".tiktok.com", "/", 2_000_000_000, 1, 1),
    ])
    temp_root, created = _redirect_temp_files(monkeypatch, tmp_path)
    real_connect = sqlite3.connect

    def fail_only_for_temp(target, *args, **kwargs):
        if "tiktok-cookies-" in str(target):
            raise sqlite3.OperationalError("agent could not open copy")
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(firefox.sqlite3, "connect", fail_only_for_temp)
    monkeypatch.setattr(firefox.Path, "home", classmethod(lambda cls: home))

    jar = firefox._load_firefox_direct("tiktok.com")

    assert jar is not None
    assert [(c.name, c.value) for c in jar] == [("sessionid", "fallback")]
    assert created
    assert list(temp_root.iterdir()) == []
