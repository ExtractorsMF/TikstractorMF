import http.cookiejar

import httpx
import respx

from tikstractormf.api import TiktokAPI
from tikstractormf.auth import cookie_header_for_url
from tikstractormf.downloader import download_media
from tikstractormf.models import Media
from tikstractormf.rate_limit import RateLimitConfig


def _cookie_jar():
    jar = http.cookiejar.CookieJar()
    for name, value, domain in [
        ("msToken", "rotated", ".tiktok.com"),
        ("tt_chain_token", "chain", ".tiktok.com"),
        ("sessionid", "tiktok-session", ".tiktok.com"),
        ("sessionid", "instagram-session", ".instagram.com"),
    ]:
        jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=True,
                path="/",
                path_specified=True,
                secure=True,
                expires=None,
                discard=False,
                comment=None,
                comment_url=None,
                rest={},
            )
        )
    return jar


def test_cookie_header_respects_target_domain():
    jar = _cookie_jar()

    assert cookie_header_for_url(jar, "https://www.tiktok.com/api/item_list") == (
        "msToken=rotated; tt_chain_token=chain; sessionid=tiktok-session"
    )
    assert cookie_header_for_url(jar, "https://www.instagram.com/") == (
        "sessionid=instagram-session"
    )


def test_tiktok_tokens_only_are_forwarded_to_approved_cdn_hosts():
    jar = _cookie_jar()

    assert (
        cookie_header_for_url(
            jar,
            "https://v16.tiktokcdn-us.com/video/tos/file.mp4",
            forward_tiktok_cdn_tokens=True,
        )
        == "msToken=rotated; tt_chain_token=chain"
    )
    assert (
        cookie_header_for_url(
            jar,
            "https://cdn.evil.example/video/tos/file.mp4",
            forward_tiktok_cdn_tokens=True,
        )
        is None
    )


def test_api_request_does_not_send_cookies_from_other_sites():
    api = TiktokAPI(
        cookies=_cookie_jar(),
        rate_limit_config=RateLimitConfig(enabled=False, max_retries=0),
    )
    seen = {}

    with respx.mock:
        respx.get("https://www.tiktok.com/profile").mock(
            side_effect=lambda request: (
                seen.update(cookie=request.headers.get("cookie")),
                httpx.Response(200, json={}),
            )[1]
        )
        api._request_with_rate_limit("GET", "https://www.tiktok.com/profile")

    assert seen["cookie"] == ("msToken=rotated; tt_chain_token=chain; sessionid=tiktok-session")


def test_api_rotated_cookie_updates_cookiejar_without_losing_other_domains():
    jar = _cookie_jar()
    api = TiktokAPI(cookies=jar)
    api._set_challenge_cookie("msToken", "fresh", ".tiktok.com", None)

    assert cookie_header_for_url(jar, "https://www.tiktok.com/") == (
        "msToken=fresh; tt_chain_token=chain; sessionid=tiktok-session"
    )
    assert cookie_header_for_url(jar, "https://www.instagram.com/") == (
        "sessionid=instagram-session"
    )


def test_api_rotated_cookie_supports_httpx_cookies():
    cookies = httpx.Cookies()
    api = TiktokAPI(cookies=cookies)
    api._set_challenge_cookie("msToken", "fresh", ".tiktok.com", None)

    assert cookies.get("msToken", domain=".tiktok.com") == "fresh"


def test_api_rotated_cookie_preserves_custom_jar_set_cookie():
    class CustomJar:
        def __init__(self):
            self.saved = []

        def set_cookie(self, cookie):
            self.saved.append(cookie)

    jar = CustomJar()
    api = TiktokAPI(cookies=jar)
    api._set_challenge_cookie("msToken", "fresh", ".tiktok.com", None)

    assert [(cookie.name, cookie.value) for cookie in jar.saved] == [("msToken", "fresh")]


def test_media_download_sends_only_tiktok_signature_tokens_to_cdn(tmp_path):
    media = Media(
        id="post1",
        post_id="post1",
        index=1,
        type="video",
        url="https://v16.tiktokcdn-us.com/video/tos/post1.mp4?sig=1",
        ext="mp4",
    )
    seen = {}

    with respx.mock:
        respx.get(media.url).mock(
            side_effect=lambda request: (
                seen.update(cookie=request.headers.get("cookie")),
                httpx.Response(200, content=b"video"),
            )[1]
        )
        download_media(
            media,
            tmp_path,
            cookies=_cookie_jar(),
            overwrite=True,
            rate_limit=False,
        )

    assert seen["cookie"] == "msToken=rotated; tt_chain_token=chain"
