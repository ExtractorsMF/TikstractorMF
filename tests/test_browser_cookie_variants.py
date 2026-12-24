"""Offline regressions for Brave profile variants and lazy browser_cookie3 use."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tikstractormf import auth
from tikstractormf._internal.cookies import browser as browser_cookies


def _fake_brave_module(captured):
    class FakeBrave:
        def __init__(self, cookie_file, *, domain_name=None, key_file=None):
            captured.append(
                {
                    "cookie_file": cookie_file,
                    "domain_name": domain_name,
                    "key_file": key_file,
                }
            )

        def load(self):
            return auth.load_cookies_dict({"sessionid": "brave-fixture"})

    return SimpleNamespace(Brave=FakeBrave)


@pytest.mark.parametrize(
    ("alias", "profile_dir"),
    [
        ("brave-origin", "Brave-Origin"),
        ("brave-origin-beta", "Brave-Origin-Beta"),
        ("brave-origin-nightly", "Brave-Origin-Nightly"),
        ("brave-beta", "Brave-Browser-Beta"),
        ("brave-nightly", "Brave-Browser-Nightly"),
    ],
)
def test_brave_variants_use_canonical_profile_paths(
    tmp_path, monkeypatch, alias, profile_dir
):
    home = tmp_path / "home"
    root = home / ".config" / "BraveSoftware" / profile_dir
    (root / "Default").mkdir(parents=True)
    (root / "Default" / "Cookies").write_bytes(b"not a real db")
    (root / "Local State").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    captured = []
    monkeypatch.setitem(sys.modules, "browser_cookie3", _fake_brave_module(captured))

    jar = auth.load_from_browser(alias, domain="tiktok.com")

    assert [(c.name, c.value) for c in jar] == [("sessionid", "brave-fixture")]
    assert captured == [{
        "cookie_file": str(root / "Default" / "Cookies"),
        "domain_name": "tiktok.com",
        "key_file": str(root / "Local State"),
    }]


def test_brave_beta_falls_back_to_legacy_directory(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = home / ".config" / "BraveSoftware" / "Brave-Beta"
    (root / "Default").mkdir(parents=True)
    (root / "Default" / "Cookies").write_bytes(b"legacy")
    (root / "Local State").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    captured = []
    monkeypatch.setitem(sys.modules, "browser_cookie3", _fake_brave_module(captured))

    assert auth.load_from_browser("brave-beta")
    assert captured[0]["cookie_file"] == str(root / "Default" / "Cookies")


def test_flatpak_brave_variants_match_canonical_profile_dirs(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    expected = {}
    for alias, dirs in browser_cookies._BRAVE_PROFILE_DIRS.items():
        root = (
            home / ".var" / "app" / "com.brave.Browser" / "config"
            / "BraveSoftware" / dirs[0]
        )
        root.mkdir(parents=True, exist_ok=True)
        expected[alias] = root

    for alias, root in expected.items():
        assert browser_cookies._flatpak_profile_dir(alias) == root


def test_firefox_direct_does_not_require_browser_cookie3(monkeypatch):
    jar = auth.load_cookies_dict({"sessionid": "direct-firefox"})
    monkeypatch.setitem(sys.modules, "browser_cookie3", None)
    monkeypatch.setattr(browser_cookies, "_load_firefox_direct", lambda _domain: jar)

    assert auth.load_from_browser("firefox") is jar


def test_chrome_missing_browser_cookie3_has_actionable_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "browser_cookie3", None)
    monkeypatch.setattr(browser_cookies, "_is_flatpak_browser", lambda _browser: False)

    with pytest.raises(ImportError, match="browser-cookie3 not installed"):
        auth.load_from_browser("chrome")


def test_unknown_browser_lists_all_supported_brave_variants(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "browser_cookie3", SimpleNamespace()
    )
    monkeypatch.setattr(browser_cookies, "_is_flatpak_browser", lambda _browser: False)

    with pytest.raises(ValueError, match="unsupported browser") as excinfo:
        auth.load_from_browser("not-a-browser")

    message = str(excinfo.value)
    for alias in browser_cookies._BRAVE_PROFILE_DIRS:
        assert alias in message
