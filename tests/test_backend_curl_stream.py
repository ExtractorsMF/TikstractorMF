"""Tests for the curl_cffi streamed response adapter."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tikstractormf._backend import _CurlStreamResponse
from tikstractormf.safety import SiteRestriction, check_response


class _RawResponse:
    def __init__(
        self,
        *,
        status_code=200,
        headers=None,
        content=b"",
        chunks=None,
        encoding="utf-8",
    ):
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content
        self._chunks = list(chunks or [])
        self._encoding = encoding
        self.iter_calls = 0

    def iter_content(self, chunk_size=None):
        self.iter_calls += 1
        yield from self._chunks

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_curl_stream_read_drains_and_caches_body():
    raw = _RawResponse(status_code=403, chunks=[b"forb", b"idden"])
    response = _CurlStreamResponse(raw)

    assert response.read() == b"forbidden"
    assert response.read() == b"forbidden"
    assert raw.iter_calls == 1
    assert response.content == b"forbidden"
    assert response.text == "forbidden"


def test_curl_stream_text_decodes_chunks_and_uses_encoding():
    raw = _RawResponse(
        headers={"content-type": "text/html"},
        chunks=["café".encode()],
    )
    response = _CurlStreamResponse(raw)

    assert response.text == "café"
    assert response.content == "café".encode()


def test_curl_stream_text_uses_preloaded_content():
    raw = SimpleNamespace(
        status_code=200,
        headers={"content-type": "application/json"},
        content=b'{"ok": true}',
        encoding="utf-8",
    )
    response = _CurlStreamResponse(raw)

    assert response.read() == b'{"ok": true}'
    assert response.text == '{"ok": true}'


def test_curl_stream_html_challenge_is_detected_by_safety():
    raw = _RawResponse(
        headers={"content-type": "text/html"},
        chunks=[b'<html><div id="cs">verify</div></html>'],
    )
    response = _CurlStreamResponse(raw)

    with pytest.raises(SiteRestriction, match="challenge_required"):
        check_response(response, media=False)


def test_curl_stream_media_content_type_is_not_consumed_on_200():
    raw = _RawResponse(headers={"content-type": "video/mp4"}, chunks=[b"video"])
    response = _CurlStreamResponse(raw)

    check_response(response, media=True)
    assert raw.iter_calls == 0
