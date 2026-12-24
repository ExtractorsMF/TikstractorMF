"""No hidden attempts or alternate CDN URL after a site restriction."""
import httpx
import pytest

from tikstractormf.api import TiktokAPI
from tikstractormf.downloader import download_media
from tikstractormf.models import Media
from tikstractormf.safety import SiteRestriction, check_response


@pytest.mark.parametrize("code", [401, 403, 429, 503])
def test_retry_after(code, monkeypatch):
    monkeypatch.setattr("tikstractormf.safety.time", lambda: 784111700)
    for value in ("77", "Sun, 06 Nov 1994 08:49:37 GMT"):
        response = httpx.Response(code, headers={"Retry-After": value})
        with pytest.raises(SiteRestriction, match="Retry-After: 77$"):
            check_response(response, media=True)


@pytest.mark.parametrize("code", [401, 403, 429])
def test_api_stops_after_one_restricted_request(code):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(code, headers={"Retry-After": "60"})

    api = TiktokAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SiteRestriction, match=f"HTTP Error {code}"):
        api._request_with_rate_limit("GET", "https://www.tiktok.com/@user")
    assert len(calls) == 1


def test_api_rejects_login_before_redirect():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(302, headers={"Location": "/login"})

    api = TiktokAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    with pytest.raises(SiteRestriction, match="challenge_required"):
        api._request_with_rate_limit("GET", "https://www.tiktok.com/@user")
    assert seen == ["/@user"]


def test_503_without_retry_after_stays_generic_error():
    # Decision D2-a: only a 503 carrying Retry-After is a site restriction.
    check_response(httpx.Response(503))


def test_503_with_retry_after_is_site_restriction():
    with pytest.raises(SiteRestriction, match="HTTP Error 503"):
        check_response(httpx.Response(503, headers={"Retry-After": "60"}), media=True)


def test_safe_mode_disables_5xx_retries():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    api = TiktokAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        api._request_with_rate_limit("GET", "https://www.tiktok.com/@user")
    assert len(calls) == 1


def test_cdn_403_does_not_retry_or_try_fallback_url(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(403)

    media = Media(
        id="123", post_id="123", index=1, type="video",
        url="https://v16-webapp-prime.us.tiktok.com/video/tos/x/v.mp4?a=1",
        fallback_urls=["https://v16-webapp-prime.us.tiktok.com/video/tos/x/v2.mp4"],
        ext="mp4",
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SiteRestriction, match="HTTP Error 403"):
        download_media(media, tmp_path, client=client, rate_limit=False,
                       stop_on_restriction=True)
    assert len(calls) == 1
    assert calls[0].url == media.url


def test_html_challenge_does_not_attempt_a_solver():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200, text='<html><div id="cs">verify</div></html>',
            headers={"content-type": "text/html"},
        )

    api = TiktokAPI({}, stop_on_restriction=True)
    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SiteRestriction, match="challenge_required"):
        api._profile_html("user")
    assert len(calls) == 1


def test_post_rehydration_does_not_queue_other_posts(monkeypatch):
    api = TiktokAPI({}, stop_on_restriction=True)
    monkeypatch.setattr(api, "_extract_sec_uid", lambda _user: "secuid")
    response = httpx.Response(200, json={
        "itemList": [{"id": "first"}, {"id": "second"}],
        "hasMore": False,
    })
    monkeypatch.setattr(api, "_request_with_rate_limit", lambda *_a, **_kw: response)
    called = []

    def fetch(_user, post_id, item=None):
        called.append(post_id)
        raise SiteRestriction("HTTP Error 403: site restriction")

    monkeypatch.setattr(api, "_fetch_post_from_page", fetch)
    with pytest.raises(SiteRestriction, match="HTTP Error 403"):
        list(api.iter_posts("user", concurrency=4))
    assert called == ["first"]


@pytest.mark.parametrize("code", [200, 403, 429])
def test_guarded_curl_stream(tmp_path, code):
    from contextlib import contextmanager
    from unittest.mock import Mock

    from tikstractormf._backend import _CurlStreamResponse

    @contextmanager
    def stream(*args, **kwargs):
        raw = Mock(status_code=code, headers={"content-type": "video/mp4"})
        raw.iter_content.return_value = [b"sample"]
        yield _CurlStreamResponse(raw)

    media = Media(
        id="123", post_id="123", index=1, type="video",
        url="https://v16-webapp-prime.us.tiktok.com/video/tos/x/v.mp4", ext="mp4",
    )
    client = Mock(stream=Mock(side_effect=stream))
    if code == 200:
        outcome = download_media(media, tmp_path, client=client, rate_limit=False,
                                 stop_on_restriction=True)
        assert outcome.path.read_bytes() == b"sample"
    else:
        with pytest.raises(SiteRestriction, match=f"HTTP Error {code}"):
            download_media(media, tmp_path, client=client, rate_limit=False,
                           stop_on_restriction=True)
    client.stream.assert_called_once()


def _cdn_media() -> Media:
    return Media(
        id="123", post_id="123", index=1, type="video",
        url="https://v16-webapp-prime.us.tiktok.com/video/tos/x/v.mp4?a=1",
        ext="mp4",
    )


def test_safe_mode_does_not_follow_cdn_redirect(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(
                302,
                headers={
                    "Location": "https://v16-webapp-prime.us.tiktok.com/video/tos/x/other.mp4",
                },
            )
        return httpx.Response(200, content=b"video")

    client = httpx.Client(
        transport=httpx.MockTransport(handler), follow_redirects=True
    )
    with pytest.raises(httpx.HTTPStatusError):
        download_media(
            _cdn_media(), tmp_path, client=client, rate_limit=False,
            stop_on_restriction=True,
        )
    assert len(calls) == 1
    assert not list(tmp_path.glob("*.mp4"))


def test_safe_mode_login_redirect_raises_site_restriction(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            302, headers={"Location": "https://www.tiktok.com/login?redirect_url=next"}
        )

    client = httpx.Client(
        transport=httpx.MockTransport(handler), follow_redirects=True
    )
    with pytest.raises(SiteRestriction, match="challenge_required"):
        download_media(
            _cdn_media(), tmp_path, client=client, rate_limit=False,
            stop_on_restriction=True,
        )
    assert len(calls) == 1


def test_normal_mode_follows_cdn_redirect(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(
                302,
                headers={
                    "Location": "https://v16-webapp-prime.us.tiktok.com/video/tos/x/v2.mp4",
                },
            )
        return httpx.Response(200, content=b"video")

    client = httpx.Client(
        transport=httpx.MockTransport(handler), follow_redirects=True
    )
    outcome = download_media(
        _cdn_media(), tmp_path, client=client, rate_limit=False
    )
    assert outcome.path.read_bytes() == b"video"
    assert len(calls) == 2


def test_safe_mode_supports_stream_clients_without_redirect_option(tmp_path):
    from contextlib import contextmanager

    calls = []

    class _HeadersOnlyClient:
        @contextmanager
        def stream(self, method, url, *, headers=None):
            calls.append((method, url, dict(headers or {})))
            yield httpx.Response(
                200, content=b"video", request=httpx.Request(method, url)
            )

        def close(self):
            pass

    outcome = download_media(
        _cdn_media(), tmp_path, client=_HeadersOnlyClient(), rate_limit=False,
        stop_on_restriction=True,
    )
    assert outcome.path.read_bytes() == b"video"
    assert len(calls) == 1
