"""Packaging and documentation coherence checks."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_docker_image_is_single_alpine_runtime():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:${PYTHON_VERSION}-alpine" in dockerfile
    assert "ENTRYPOINT [\"tikstractormf\"]" in dockerfile
    # Tikstractor normal flow does not need Playwright/Chromium.
    assert "playwright install chromium" not in dockerfile
    assert "COPY scripts ./scripts" not in dockerfile


def test_project_has_no_unused_changelog_file():
    assert not (ROOT / "CHANGELOG.md").exists()
    assert "CHANGELOG.md" not in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "CHANGELOG.md" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_release_workflow_documents_no_changelog():
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "does not maintain a CHANGELOG.md" in workflow
    assert "--no-changelog" in workflow


def test_pyproject_keywords_cover_tiktok_scraper_searches():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r"keywords\s*=\s*\[(.*?)\]", text, re.DOTALL)
    assert match is not None
    keywords = set(re.findall(r'"([^"]+)"', match.group(1)))
    for expected in (
        "tiktok",
        "tiktok-scraper",
        "tiktok-downloader",
        "tiktok-video-downloader",
        "social-media-downloader",
    ):
        assert expected in keywords
    assert "MFApplications TikTok extractor" in text


def test_missing_core_curl_cffi_error_points_to_core_install(monkeypatch):
    from tikstractormf import _backend

    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    with pytest.raises(ImportError) as excinfo:
        _backend.CurlClient(impersonate="chrome")
    message = str(excinfo.value)
    assert "[antibot]" not in message
    assert "pip install tikstractormf" in message


def test_missing_curl_cffi_warning_points_to_core_install(monkeypatch, capsys):
    from tikstractormf import client

    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    scraper = client.Tiktokscraper(cookies={}, rate_limit=False)
    try:
        warning = capsys.readouterr().err
    finally:
        scraper.close()
    assert "curl_cffi not installed" in warning
    assert "[antibot]" not in warning
    assert "pip install tikstractormf" in warning


def test_missing_browser_cookie3_error_points_to_core_install(monkeypatch):
    from tikstractormf import auth
    from tikstractormf._internal.cookies import browser as browser_cookies

    monkeypatch.setitem(sys.modules, "browser_cookie3", None)
    monkeypatch.setattr(browser_cookies, "_is_flatpak_browser", lambda _browser: False)

    with pytest.raises(ImportError) as excinfo:
        auth.load_from_browser("chrome")
    message = str(excinfo.value)
    assert "browser-cookie3 not installed" in message
    assert "[browser]" not in message
    assert "pip install tikstractormf" in message


def test_docstrings_describe_current_cookie_and_http_behavior():
    from tikstractormf import api
    from tikstractormf._internal.cookies import browser

    assert api.__doc__ is not None
    assert "Playwright-based" not in api.__doc__
    assert browser.load_from_browser.__doc__ is not None
    assert "copies the DB to /tmp" not in browser.load_from_browser.__doc__
    assert "0600" in browser.load_from_browser.__doc__
