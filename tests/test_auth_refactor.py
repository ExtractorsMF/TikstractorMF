"""Offline compatibility checks for the auth module's original import surface."""

import http.cookiejar
import sys
from types import SimpleNamespace

import httpx
import pytest

from tikstractormf import auth
from tikstractormf._internal.cookies import browser as _browser_cookies
from tikstractormf._internal.cookies import headers as _cookie_headers
from tikstractormf._internal.cookies import netscape as _netscape_cookies


def test_auth_imports_still_point_to_implementations():
    assert auth.cookie_header_for_url is _cookie_headers.cookie_header_for_url
    assert auth.get_csrf_token is _cookie_headers.get_csrf_token
    assert auth.load_netscape_cookies is _netscape_cookies.load_netscape_cookies
    assert auth.ensure_netscape_header is _netscape_cookies.ensure_netscape_header
    assert auth.load_cookies_dict is _netscape_cookies.load_cookies_dict
    assert auth.load_from_browser is _browser_cookies.load_from_browser


def test_netscape_export_keeps_http_only_and_separate_domains(tmp_path):
    exported = tmp_path / "cookies.txt"
    exported.write_text(
        "# scrapmf-source: test\n"
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\ttiktok-value\n"
        ".instagram.com TRUE / FALSE 0 sessionid instagram-value\n"
        "this is not a cookie\n",
        encoding="utf-8",
    )
    jar = auth.load_netscape_cookies(exported)
    cookies = {(c.domain, c.name): c for c in jar}
    assert cookies[(".tiktok.com", "sessionid")].value == "tiktok-value"
    assert cookies[(".tiktok.com", "sessionid")].has_nonstandard_attr("HttpOnly")
    assert cookies[(".tiktok.com", "sessionid")].secure
    assert cookies[(".instagram.com", "sessionid")].value == "instagram-value"
    assert auth.cookie_header_for_url(jar, "https://www.tiktok.com/") == (
        "sessionid=tiktok-value"
    )
    assert auth.cookie_header_for_url(jar, "https://www.instagram.com/") == (
        "sessionid=instagram-value"
    )


def test_netscape_expiration_and_invalid_format(tmp_path):
    exported = tmp_path / "cookies.txt"
    exported.write_text(
        "# Netscape HTTP Cookie File\n"
        ".tiktok.com\tTRUE\t/\tTRUE\t1\tsessionid\texpired\n",
        encoding="utf-8",
    )
    assert len(auth.load_netscape_cookies(exported)) == 1
    assert len(auth.load_netscape_cookies(exported, ignore_expires=False)) == 0
    exported.write_text('{"cookies": []}', encoding="utf-8")
    with pytest.raises(http.cookiejar.LoadError, match="not JSON"):
        auth.load_netscape_cookies(exported)


def test_mapping_and_csrf_token_still_work():
    jar = auth.load_cookies_dict({"msToken": "token"}, domain=".tiktok.com")
    assert auth.get_csrf_token(jar) == "token"
    assert auth.get_csrf_token(httpx.Cookies({"csrftoken": "csrf"})) == "csrf"


def test_browser_loader_prefers_direct_firefox(monkeypatch):
    jar = auth.load_cookies_dict({"sessionid": "fixture"})
    monkeypatch.setitem(sys.modules, "browser_cookie3", SimpleNamespace())
    monkeypatch.setattr(_browser_cookies, "_load_firefox_direct", lambda _domain: jar)
    assert auth.load_from_browser("firefox") is jar


def test_flatpak_browser_failure_does_not_fall_through(monkeypatch):
    monkeypatch.setitem(sys.modules, "browser_cookie3", SimpleNamespace())
    monkeypatch.setattr(_browser_cookies, "_is_flatpak_browser", lambda _browser: True)
    monkeypatch.setattr(_browser_cookies, "_load_flatpak_chromium", lambda *_args: None)
    with pytest.raises(ValueError, match="could not read cookies from Flatpak"):
        auth.load_from_browser("brave")


def test_brave_dispatch_keeps_browser_cookie3_loader(monkeypatch):
    jar = auth.load_cookies_dict({"sessionid": "fixture"})
    fake = SimpleNamespace(brave=lambda *, domain_name: jar)
    monkeypatch.setitem(sys.modules, "browser_cookie3", fake)
    monkeypatch.setattr(_browser_cookies, "_is_flatpak_browser", lambda _browser: False)
    assert auth.load_from_browser("brave") is jar
