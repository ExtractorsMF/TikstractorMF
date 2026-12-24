import pytest

from tikstractormf._parsing import (
    _guess_ext,
    _image_urls,
    parse_item,
    parse_profile_html,
    parse_story_item,
)


def _video_item():
    return {
        "id": "1234567890",
        "desc": "hello",
        "createTime": 1700000000,
        "author": {"uniqueId": "user1", "id": "999"},
        "video": {
            "playAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/.../v.mp4?a=1",
            "cover": "https://p16-sign.tiktokcdn.com/obj/cover.jpg",
            "width": 1080,
            "height": 1920,
            "duration": 10,
        },
    }


def _photo_item():
    return {
        "id": "9876543210",
        "desc": "photos",
        "createTime": 1700000001,
        "author": {"uniqueId": "user2"},
        "imagePost": {
            "images": [
                {"imageURL": "https://p16-sign.tiktokcdn.com/obj/p1.jpg"},
                {"imageURL": "https://p16-sign.tiktokcdn.com/obj/p2.jpg"},
            ]
        },
    }


def test_parse_video_item():
    post = parse_item(_video_item())
    assert post is not None
    assert post.id == "1234567890"
    assert post.username == "user1"
    assert len(post.media) == 1
    assert post.media[0].type == "video"
    assert post.media[0].url.startswith("https://v16-webapp-prime.us.tiktok.com")


def _video_item_bitrate():
    return {
        "id": "1234567890",
        "desc": "hello",
        "createTime": 1700000000,
        "author": {"uniqueId": "user1", "id": "999"},
        "video": {
            "playAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/.../play.mp4?a=1",
            "downloadAddr": "https://v16-webapp-prime.us.tiktok.com/video/tos/.../download.mp4?a=1",
            "cover": "https://p16-sign.tiktokcdn.com/obj/cover.jpg",
            "bitrateInfo": [
                {
                    "PlayAddr": {
                        "UrlList": [
                            "https://v16-webapp-prime.us.tiktok.com/video/tos/.../b1.mp4?a=1",
                            "https://v19-webapp-prime.us.tiktok.com/video/tos/.../b1b.mp4?a=1",
                        ],
                        "Width": 720,
                        "Height": 1280,
                    }
                },
                {
                    "PlayAddr": {
                        "UrlList": [
                            "https://v16-webapp-prime.us.tiktok.com/video/tos/.../b2.mp4?a=1",
                        ],
                        "Width": 1080,
                        "Height": 1920,
                    }
                },
            ],
        },
    }


def test_parse_video_bitrate_candidates():
    post = parse_item(_video_item_bitrate())
    assert post is not None
    m = post.media[0]
    assert m.url == "https://v16-webapp-prime.us.tiktok.com/video/tos/.../download.mp4?a=1"
    assert "https://v16-webapp-prime.us.tiktok.com/video/tos/.../b2.mp4?a=1" in m.fallback_urls
    assert "https://v16-webapp-prime.us.tiktok.com/video/tos/.../play.mp4?a=1" in m.fallback_urls


def test_parse_photo_item():
    post = parse_item(_photo_item())
    assert post is not None
    assert post.id == "9876543210"
    assert len(post.media) == 2
    assert all(m.type == "image" for m in post.media)


def _photo_item_nested():
    return {
        "id": "9876543210",
        "desc": "photos",
        "createTime": 1700000001,
        "author": {"uniqueId": "user2"},
        "imagePost": {
            "images": [
                {"imageURL": {"urlList": [
                    "https://p16-sign.tiktokcdn.com/obj/p1.jpg?x=1",
                    "https://p16-sign.tiktokcdn.com/obj/p1b.jpg?x=1",
                ]}},
            ]
        },
    }


def test_parse_photo_nested_url_list():
    post = parse_item(_photo_item_nested())
    assert post is not None
    assert len(post.media) == 1
    assert post.media[0].url == "https://p16-sign.tiktokcdn.com/obj/p1.jpg?x=1"
    assert "https://p16-sign.tiktokcdn.com/obj/p1b.jpg?x=1" in post.media[0].fallback_urls


def test_parse_invalid():
    assert parse_item({}) is None
    assert parse_item({"id": "x"}) is None


@pytest.mark.parametrize("parser", [parse_item, parse_story_item])
def test_display_image_nested_list_keeps_entire_carousel(parser):
    item = {
        "id": "9876543210",
        "author": {"uniqueId": "user2"},
        "imagePost": {"images": [
            {"imageURL": "https://p16.tiktokcdn.com/first.jpg"},
            {"displayImage": {"urlList": [
                "https://p16.tiktokcdn.com/second.webp",
                "https://p16.tiktokcdn.com/second-alt.webp",
            ]}},
            {"image": {"imageURL": {"UrlList": [
                "https://p16.tiktokcdn.com/third.png",
            ]}}},
        ]},
    }
    post = parser(item)
    assert post is not None
    assert [m.index for m in post.media] == [1, 2, 3]
    assert [m.id for m in post.media] == [
        "9876543210_1", "9876543210_2", "9876543210_3"
    ]
    assert [m.ext for m in post.media] == ["jpg", "webp", "png"]
    assert post.media[1].fallback_urls == [
        "https://p16.tiktokcdn.com/second-alt.webp"
    ]
    assert all(m.story == (parser is parse_story_item) for m in post.media)


@pytest.mark.parametrize("parser", [parse_item, parse_story_item])
def test_malformed_carousel_image_does_not_drop_other_images_or_reindex(parser):
    item = {
        "id": "9876543210",
        "imagePost": {"images": [
            {"displayImage": {"urlList": [{"invalid": "not a URL"}]}},
            {"imageURL": "https://p16.tiktokcdn.com/second.jpg"},
        ]},
    }
    post = parser(item)
    assert post is not None
    assert len(post.media) == 1
    assert post.media[0].index == 2
    assert post.media[0].id == "9876543210_2"


@pytest.mark.parametrize("parser", [parse_item, parse_story_item])
def test_photo_audio_keeps_m4a_extension(parser):
    item = {
        "id": "9876543210",
        "imagePost": {"images": [
            {"imageURL": "https://p16.tiktokcdn.com/photo.jpg"}
        ]},
        "music": {"playUrl": "https://v16.tiktokcdn.com/song.m4a?token=test"},
    }
    post = parser(item, extract_audio=True)
    assert post is not None
    audio = next(m for m in post.media if m.type == "audio")
    assert audio.index == 2
    assert audio.ext == "m4a"
    assert audio.filename() == "9876543210_audio.m4a"


@pytest.mark.parametrize("url,hint,expected", [
    ("https://cdn.example.org/audio.m4a", None, "m4a"),
    ("https://cdn.example.org/audio", "audio/mp4", "m4a"),
    ("https://cdn.example.org/audio?mime_type=audio%2Fmpeg", None, "mp3"),
    ("https://cdn.example.org/audio?format=aac", None, "aac"),
])
def test_audio_extension_detection(url, hint, expected):
    assert _guess_ext(url, hint) == expected


def test_legacy_parsing_imports_still_reference_focused_modules():
    from tikstractormf._internal.parsing import media as _media_parsing
    from tikstractormf._internal.parsing import post as _post_parsing
    from tikstractormf._internal.parsing import profile as _profile_parsing
    from tikstractormf._internal.parsing import story as _story_parsing

    assert _guess_ext is _media_parsing._guess_ext
    assert _image_urls is _media_parsing._image_urls
    assert parse_item is _post_parsing.parse_item
    assert parse_profile_html is _profile_parsing.parse_profile_html
    assert parse_story_item is _story_parsing.parse_story_item


def test_image_url_priority_and_duplicate_fallbacks():
    primary, fallbacks = _image_urls({
        "imageURL": {"urlList": ["https://cdn.example/a.jpg", "https://cdn.example/b.jpg"]},
        "displayImage": {"UrlList": ["https://cdn.example/a.jpg", "https://cdn.example/c.jpg"]},
        "image": {"url": "https://cdn.example/d.jpg"},
    })
    assert primary == "https://cdn.example/a.jpg"
    assert fallbacks == [
        "https://cdn.example/b.jpg",
        "https://cdn.example/c.jpg",
        "https://cdn.example/d.jpg",
    ]


@pytest.mark.parametrize("html, expected", [
    (
        r'{"avatarLarger":"https:\/\/cdn.example\/large.webp?x=1\u0026y=2",'
        r'"avatarMedium":"https:\/\/cdn.example\/medium.jpg"}',
        "https://cdn.example/large.webp?x=1&y=2",
    ),
    ('{"avatarMedium":"https://cdn.example/medium.jpg"}', "https://cdn.example/medium.jpg"),
    ("<html>no avatar</html>", None),
])
def test_profile_avatar_precedence_and_escaping(html, expected):
    assert parse_profile_html(html) == expected
