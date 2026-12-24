from tikstractormf.template import render_directory, render_filename


def _render(template, **kwargs):
    defaults = {
        "post_id": "123",
        "media_id": "456",
        "username": "person",
        "category": "tiktok",
        "subcategory": "posts",
        "extension": "mp4",
        "num": 3,
        "date_iso": "2024-01-02T00:00:00+00:00",
        "version": "v9",
        "file_id": "file7",
    }
    defaults.update(kwargs)
    return render_filename(template, **defaults)


def test_render_directory_no_traversal():
    rendered = render_directory("{username}", username="../../etc/passwd")
    assert "/" not in rendered

    assert ".." not in rendered


def test_render_directory_sanitizes_slashes():
    rendered = render_directory("{username}", username="a/b")
    assert "/" not in rendered


def test_render_filename_supports_all_documented_variables():
    result = _render(
        "{post_id}-{media_id}-{username}-{category}-{subcategory}-"
        "{extension}-{ext}-{version}-{file_id}"
    )
    assert result == "123-456-person-tiktok-posts-mp4-mp4-v9-file7"


def test_render_filename_date_and_num_formats():
    assert _render("{date}") == "2024-01-02"
    assert _render("{date:%Y-%m-%d}") == "2024-01-02"
    assert _render("{date:%Y}") == "2024"
    assert _render("{num}") == "3"
    assert _render("{num:02d}") == "03"
    assert _render("{num:2d}") == "03"


def test_render_filename_values_are_not_reprocessed():
    result = _render(
        "{username}.{extension}",
        username="{extension}",
        extension="mp4",
    )
    assert result == "{extension}.mp4"
    assert _render(
        "{post_id}-{media_id}", post_id="{media_id}", media_id="456"
    ) == "{media_id}-456"


def test_render_filename_unknown_placeholders_are_preserved():
    assert _render("{unknown}-{post_id}") == "{unknown}-123"
    assert _render("{post_id:format}") == "{post_id:format}"


def test_render_directory_single_pass_and_aliases():
    rendered = render_directory(
        ["{username}", "{user}", "{category}", "{subcategory}",
         "{scrapmf_root}", "{scarpmf_root}", "{unknown}"],
        username="{category}",
        category="tiktok",
        subcategory="posts",
        scrapmf_root="root",
    )
    assert rendered == (
        "{category}/{category}/tiktok/posts/root/root/{unknown}"
    )
