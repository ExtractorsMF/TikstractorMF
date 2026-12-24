"""Thread-safety regressions for reading and rotating cookie jars."""

from __future__ import annotations

import http.cookiejar
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx

from tikstractormf._internal.cookies import headers as cookie_headers


def _cookie(domain: str, name: str, value: str, path: str = "/"):
    return http.cookiejar.Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=True,
        domain_initial_dot=True,
        path=path,
        path_specified=True,
        secure=True,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest={},
    )


def test_snapshot_cookies_takes_jar_lock_before_iterating():
    events = []

    class TrackingLock:
        def __enter__(self):
            events.append("enter")
            return self

        def __exit__(self, *_args):
            events.append("exit")
            return False

    class FakeJar:
        def __init__(self, items):
            self.items = list(items)
            self._cookies_lock = TrackingLock()

        def __bool__(self):
            return bool(self.items)

        def __iter__(self):
            assert events[-1] == "enter", "iterated the jar outside its lock"
            return iter(self.items)

    c = _cookie(".tiktok.com", "sessionid", "value")
    jar = FakeJar([c])
    snapshot = cookie_headers._snapshot_cookies(jar)

    assert events == ["enter", "exit"]
    assert snapshot == [c]
    assert snapshot is not jar.items


def test_cookie_reads_survive_concurrent_cookie_rotation():
    jar = http.cookiejar.CookieJar()
    jar.set_cookie(_cookie(".tiktok.com", "msToken", "rotated"))
    jar.set_cookie(_cookie(".tiktok.com", "tt_chain_token", "chain"))
    readers = 4
    iterations = 600
    barrier = Barrier(readers + 1)
    errors = []

    def read_loop():
        try:
            barrier.wait(timeout=5)
            for _ in range(iterations):
                header = cookie_headers.cookie_header_for_url(
                    jar, "https://www.tiktok.com/api/item_list"
                )
                assert header is not None
                assert cookie_headers.get_csrf_token(jar) is not None
        except BaseException as exc:  # fail the test with the exact exception
            errors.append(exc)

    def write_loop():
        barrier.wait(timeout=5)
        for i in range(iterations):
            # Unique domains/paths grow the nested dictionaries, which is what
            # used to invalidate a concurrent CookieJar.__iter__.
            jar.set_cookie(_cookie(
                f".d{i}.tiktok.com", f"c{i}", str(i), path=f"/p{i}"
            ))

    with ThreadPoolExecutor(max_workers=readers + 1) as executor:
        futures = [executor.submit(read_loop) for _ in range(readers)]
        futures.append(executor.submit(write_loop))
        for future in futures:
            future.result()

    assert errors == []
    final_header = cookie_headers.cookie_header_for_url(
        jar, "https://www.tiktok.com/api/item_list"
    )
    assert "msToken=rotated" in final_header
    assert "tt_chain_token=chain" in final_header


def test_httpx_cookie_snapshot_avoids_name_conflicts():
    cookies = httpx.Cookies()
    cookies.set("sessionid", "tiktok", domain=".tiktok.com", path="/")
    cookies.set("sessionid", "instagram", domain=".instagram.com", path="/")
    cookies.set("msToken", "token", domain=".tiktok.com", path="/")

    assert cookie_headers.cookie_header_for_url(
        cookies, "https://www.tiktok.com/"
    ) == "sessionid=tiktok; msToken=token"
    assert cookie_headers.cookie_header_for_url(
        cookies, "https://www.instagram.com/"
    ) == "sessionid=instagram"
    assert cookie_headers.get_csrf_token(cookies) == "token"
