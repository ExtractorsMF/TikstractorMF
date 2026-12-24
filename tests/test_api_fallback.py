import httpx
import pytest
import respx

from tikstractormf.api import TiktokAPI
from tikstractormf.safety import SiteRestriction


def test_fetch_post_falls_back_on_403():
    api = TiktokAPI(cookies=None)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]

    item = {
        "id": "1234567890",
        "desc": "hello",
        "createTime": 1700000000,
        "author": {"uniqueId": "user1"},
        "video": {
            "downloadAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/x/d.mp4?a=1",
        },
    }

    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            return_value=httpx.Response(200, json={"itemList": [item], "hasMorePrevious": False})
        )
        respx.get(url__regex=r".*tiktok\.com/@user1/video/1234567890.*").mock(
            return_value=httpx.Response(403)
        )
        posts = api.get_posts("user1", limit=1, concurrency=1)

    assert len(posts) == 1
    assert posts[0].id == "1234567890"
    assert "d.mp4" in posts[0].media[0].url


def test_fetch_post_from_page_direct_fallback():
    api = TiktokAPI(cookies=None)
    item = {
        "id": "999",
        "author": {"uniqueId": "u"},
        "video": {"playAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/y/v.mp4?x=1"},
    }
    api._item_by_id = {"999": item}
    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(return_value=httpx.Response(403))
        post = api._fetch_post_from_page("u", "999")
    assert post is not None
    assert post.id == "999"


def test_direct_post_rejects_unrelated_rehydration_data():
    api = TiktokAPI(cookies=None)
    item = {
        "id": "123",
        "author": {"uniqueId": "u"},
        "video": {"playAddr": "https://v16.tiktokcdn.com/video/123.mp4"},
    }
    import json

    html = (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        + json.dumps({"__DEFAULT_SCOPE__": {
            "webapp.video-detail": {"itemInfo": {"itemStruct": item}}
        }})
        + "</script>"
    )
    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(
            return_value=httpx.Response(200, text=html)
        )
        assert api.get_post("u", "999") is None


def test_direct_post_reads_requested_id_without_listing():
    api = TiktokAPI(cookies=None)
    item = {
        "id": "999",
        "author": {"uniqueId": "u"},
        "video": {"playAddr": "https://v16.tiktokcdn.com/video/999.mp4"},
    }
    import json

    html = (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        + json.dumps({"__DEFAULT_SCOPE__": {
            "webapp.video-detail": {"itemInfo": {"itemStruct": item}}
        }})
        + "</script>"
    )
    with respx.mock:
        page = respx.get("https://www.tiktok.com/@u/video/999").mock(
            return_value=httpx.Response(200, text=html)
        )
        post = api.get_post("u", "999")
    assert page.called
    assert post is not None
    assert post.id == "999"


def test_direct_photo_uses_photo_page_and_permalink():
    import json

    api = TiktokAPI(cookies=None)
    item = {
        "id": "999",
        "author": {"uniqueId": "u"},
        "imagePost": {"images": [
            {"imageURL": "https://p16.tiktokcdn.com/picture.jpg"}
        ]},
    }
    html = (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        + json.dumps({"__DEFAULT_SCOPE__": {
            "webapp.video-detail": {"itemInfo": {"itemStruct": item}}
        }})
        + "</script>"
    )
    with respx.mock:
        page = respx.get("https://www.tiktok.com/@u/photo/999").mock(
            return_value=httpx.Response(200, text=html)
        )
        post = api.get_post("u", "999", kind="photo")
    assert page.called
    assert post is not None
    assert post.id == "999"
    assert post.permalink == "https://www.tiktok.com/@u/photo/999"


def test_direct_post_keeps_identity_when_signed_media_url_changes():
    import json

    api = TiktokAPI(cookies=None)

    def html_for(token):
        item = {
            "id": "999",
            "author": {"uniqueId": "u"},
            "video": {"playAddr": f"https://v16.tiktokcdn.com/video/999.mp4?token={token}"},
        }
        return (
            '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
            + json.dumps({"__DEFAULT_SCOPE__": {
                "webapp.video-detail": {"itemInfo": {"itemStruct": item}}
            }})
            + "</script>"
        )

    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(side_effect=[
            httpx.Response(200, text=html_for("first")),
            httpx.Response(200, text=html_for("second")),
        ])
        first = api.get_post("u", "999")
        second = api.get_post("u", "999")
    assert first is not None and second is not None
    assert first.media[0].url != second.media[0].url
    assert first.id == second.id == "999"
    assert first.media[0].filename() == second.media[0].filename() == "999.mp4"


def test_direct_post_restriction_does_not_fall_back_to_profile():
    api = TiktokAPI(cookies=None, stop_on_restriction=True)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "60"})

    api._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SiteRestriction, match="Retry-After: 60"):
        api.get_post("u", "999")
    assert calls == ["/@u/video/999"]
    api.close()


def test_fetch_post_falls_back_on_empty_script():
    api = TiktokAPI(cookies=None)
    item = {
        "id": "999",
        "author": {"uniqueId": "u"},
        "video": {"playAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/y/v.mp4?x=1"},
    }
    api._item_by_id = {"999": item}
    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(
            return_value=httpx.Response(200, text="<html>no script</html>")
        )
        post = api._fetch_post_from_page("u", "999")
    assert post is not None
    assert post.id == "999"


def test_fetch_post_falls_back_on_invalid_json():
    api = TiktokAPI(cookies=None)
    item = {
        "id": "999",
        "author": {"uniqueId": "u"},
        "video": {"playAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/y/v.mp4?x=1"},
    }
    api._item_by_id = {"999": item}
    bad_html = (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        '{not json}</script>'
    )
    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(
            return_value=httpx.Response(200, text=bad_html)
        )
        post = api._fetch_post_from_page("u", "999")
    assert post is not None
    assert post.id == "999"


def test_fetch_post_falls_back_on_missing_itemstruct():
    api = TiktokAPI(cookies=None)
    item = {
        "id": "999",
        "author": {"uniqueId": "u"},
        "video": {"playAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/y/v.mp4?x=1"},
    }
    api._item_by_id = {"999": item}
    html = (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        '{"__DEFAULT_SCOPE__":{"webapp.video-detail":{"itemInfo":{}}}}'
        '</script>'
    )
    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(
            return_value=httpx.Response(200, text=html)
        )
        post = api._fetch_post_from_page("u", "999")
    assert post is not None
    assert post.id == "999"


def test_fetch_post_no_item_returns_none():
    api = TiktokAPI(cookies=None)
    with respx.mock:
        respx.get("https://www.tiktok.com/@u/video/999").mock(return_value=httpx.Response(403))
        post = api._fetch_post_from_page("u", "999")
    assert post is None


def _item(post_id: str, create_time: int) -> dict:
    return {
        "id": post_id,
        "desc": "d",
        "createTime": create_time,
        "author": {"uniqueId": "user1"},
        "video": {"playAddr": f"https://v16-webapp-prime.us.tiktok.com/video/tos/x/{post_id}.mp4?a=1"},
    }


def test_iter_posts_paginates_two_pages():
    api = TiktokAPI(cookies=None)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]

    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            side_effect=[
                httpx.Response(200, json={
                    "itemList": [_item("1", 1700000000)],
                    "hasMorePrevious": True,
                }),
                httpx.Response(200, json={
                    "itemList": [_item("2", 1699999999)],
                    "hasMorePrevious": False,
                }),
            ]
        )
        respx.get(url__regex=r".*tiktok\.com/@user1/video/.*").mock(
            return_value=httpx.Response(403)
        )
        posts = api.get_posts("user1", limit=2, concurrency=1)

    assert [p.id for p in posts] == ["1", "2"]
    assert api.last_report.pages_fetched == 2


def test_iter_posts_reports_yielded_posts_without_retaining_full_results():
    api = TiktokAPI(cookies=None)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]
    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            return_value=httpx.Response(200, json={
                "itemList": [_item("1", 1700000000), _item("2", 1699999999)],
                "hasMore": False,
            })
        )
        respx.get(url__regex=r".*tiktok\.com/@user1/video/.*").mock(
            return_value=httpx.Response(403)
        )
        posts = api.iter_posts("user1", concurrency=1)
        first = next(posts)
        assert first.id == "1"
        assert api.last_report.posts == 1
        assert api.last_report.media == 1
        posts.close()


def test_iter_posts_bounds_recent_raw_item_cache(monkeypatch):
    from tikstractormf._parsing import parse_item

    api = TiktokAPI(cookies=None)
    monkeypatch.setattr(api, "_extract_sec_uid", lambda _user: "sec123")
    items = [_item(str(i), 1700000000 - i) for i in range(300)]
    monkeypatch.setattr(
        api, "_request_with_rate_limit",
        lambda *_args, **_kwargs: httpx.Response(
            200, json={"itemList": items, "hasMore": False}
        ),
    )
    monkeypatch.setattr(
        api, "_fetch_post_from_page",
        lambda _user, _id, item=None: parse_item(item),
    )

    posts = api.get_posts("user1", concurrency=4)
    assert len(posts) == api.last_report.posts == 300
    assert len(api._item_by_id) == 256
    assert "0" not in api._item_by_id
    assert "299" in api._item_by_id


def test_iter_posts_has_more_field():
    api = TiktokAPI(cookies=None)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]

    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            side_effect=[
                httpx.Response(200, json={
                    "itemList": [_item("1", 1700000000)],
                    "hasMore": True,
                }),
                httpx.Response(200, json={
                    "itemList": [_item("2", 1699999999)],
                    "hasMore": False,
                }),
            ]
        )
        respx.get(url__regex=r".*tiktok\.com/@user1/video/.*").mock(
            return_value=httpx.Response(403)
        )
        posts = api.get_posts("user1", limit=2, concurrency=1)

    assert [p.id for p in posts] == ["1", "2"]
    assert api.last_report.pages_fetched == 2


def test_iter_posts_api_error_on_invalid_json():
    api = TiktokAPI(cookies=None)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]

    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            return_value=httpx.Response(200, text="not json")
        )
        posts = api.get_posts("user1", limit=1, concurrency=1)

    assert posts == []
    assert "invalid json" in api.last_report.api_error


def test_iter_posts_no_secuid_used_fallback_false():
    api = TiktokAPI(cookies=None)
    api._extract_sec_uid = lambda username: None  # type: ignore[assignment]
    posts = api.get_posts("user1")
    assert posts == []
    assert api.last_report.used_fallback is False


def test_solve_challenge_returns_false_without_challenge():
    api = TiktokAPI(cookies=None)
    assert api._solve_challenge("<html>no challenge</html>") is False


def test_capture_rotated_cookies_noop_on_none():
    api = TiktokAPI(cookies=None)
    # Should not raise
    api._capture_rotated_cookies(None)


def test_verbose_false_suppresses_progress(capsys):
    api = TiktokAPI(cookies=None, verbose=False)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]
    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            return_value=httpx.Response(200, json={
                "itemList": [_item("1", 1700000000)],
                "hasMorePrevious": False,
            })
        )
        respx.get(url__regex=r".*tiktok\.com/@user1/video/.*").mock(
            return_value=httpx.Response(403)
        )
        api.get_posts("user1", limit=1, concurrency=1)
    captured = capsys.readouterr()
    assert "listing posts" not in captured.err
    assert "fetching posts" not in captured.err


def test_verbose_true_shows_progress(capsys):
    api = TiktokAPI(cookies=None, verbose=True)
    api._extract_sec_uid = lambda username: "sec123"  # type: ignore[assignment]
    with respx.mock:
        respx.get(url__regex=r".*creator/item_list.*").mock(
            return_value=httpx.Response(200, json={
                "itemList": [_item("1", 1700000000)],
                "hasMorePrevious": False,
            })
        )
        respx.get(url__regex=r".*tiktok\.com/@user1/video/.*").mock(
            return_value=httpx.Response(403)
        )
        api.get_posts("user1", limit=1, concurrency=1)
    captured = capsys.readouterr()
    assert "listing posts" in captured.err
