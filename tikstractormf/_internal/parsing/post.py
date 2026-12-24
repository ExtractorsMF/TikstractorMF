"""Interpret a TikTok post item, preserving its media identities and order."""

from __future__ import annotations

from datetime import datetime, timezone

from tikstractormf._internal.parsing.media import _guess_ext, _image_urls
from tikstractormf.models import Media, Post


def parse_item(item: dict, fallback_username: str | None = None,
               extract_audio: bool = False) -> Post | None:
    """Parse one TikTok item (from item_list) into a Post."""
    try:
        vid = str(item.get("id") or "")
        if not vid:
            return None
        author = item.get("author") or {}
        username = author.get("uniqueId") or fallback_username or "unknown"
        desc = item.get("desc")
        create_time = item.get("createTime")
        datetime_iso = None
        if create_time:
            try:
                datetime_iso = datetime.fromtimestamp(int(create_time), tz=timezone.utc).isoformat()
            except Exception:
                pass
        permalink = f"https://www.tiktok.com/@{username}/video/{vid}"

        medias: list[Media] = []
        video = item.get("video") or {}
        # Prefer best quality from bitrateInfo
        play_addr = None
        format_hint = video.get("format")
        bitrate_info = video.get("bitrateInfo")
        bitrate_candidates: list[str] = []
        if isinstance(bitrate_info, list) and bitrate_info:
            # pick highest width*height
            best_score = -1
            best_url_list: list[str] = []
            for bi in bitrate_info:
                pa = bi.get("PlayAddr") or {}
                url_list = pa.get("UrlList") or []
                if not url_list:
                    continue
                for u in url_list:
                    if u and u not in bitrate_candidates:
                        bitrate_candidates.append(u)
                w = int(pa.get("Width") or 0)
                h = int(pa.get("Height") or 0)
                score = w * h
                if score > best_score:
                    best_score = score
                    play_addr = url_list[0]
                    best_url_list = list(url_list)
            if not play_addr and bitrate_info:
                first = bitrate_info[0].get("PlayAddr", {}).get("UrlList") or []
                if first:
                    play_addr = first[0]
                    best_url_list = list(first)
            if best_url_list:
                for u in best_url_list:
                    if u and u not in bitrate_candidates:
                        bitrate_candidates.append(u)
        if not play_addr:
            play_addr = video.get("playAddr") or video.get("downloadAddr")
        cover = video.get("cover") or video.get("originCover") or video.get("dynamicCover")
        download_addr = video.get("downloadAddr")
        # Prefer downloadAddr unless it is a watermarked "logo" variant, in
        # which case playAddr is usually the clean source.
        if download_addr and "logo" in download_addr.lower() and play_addr:
            primary = play_addr
        else:
            primary = download_addr or play_addr

        # Collect all download candidates, preferring downloadAddr, then playAddr,
        # then every UrlList entry from bitrateInfo. Dedup while preserving order.
        all_candidates: list[str] = []
        for cand in (
            download_addr,
            play_addr,
            video.get("playAddr"),
            *bitrate_candidates,
        ):
            if cand and cand not in all_candidates:
                all_candidates.append(cand)

        fallback_urls: list[str] = []
        if primary:
            for cand in all_candidates:
                if cand and cand != primary and cand not in fallback_urls:
                    fallback_urls.append(cand)
            ext = _guess_ext(primary, format_hint or video.get("format"))
            medias.append(
                Media(
                    id=vid, post_id=vid, index=1, type="video", url=primary,
                    fallback_urls=fallback_urls, ext=ext,
                )
            )
        # photo posts
        image_post = item.get("imagePost") or {}
        images = image_post.get("images") or []
        if images and not play_addr:
            for idx, img in enumerate(images):
                iu, img_fallbacks = _image_urls(img)
                if not iu:
                    continue
                ext = _guess_ext(iu)
                mid = vid if len(images) == 1 else f"{vid}_{idx+1}"
                medias.append(
                    Media(
                        id=mid, post_id=vid, index=idx + 1, type="image", url=iu,
                        fallback_urls=img_fallbacks, ext=ext,
                    )
                )
        # Audio track attached to a photo carousel (gallery-dl extracts it when
        # audio=True). Only add when the item has no playable video.
        music = item.get("music") or {}
        music_url = music.get("playUrl")
        if extract_audio and images and not play_addr and music_url:
            ext = _guess_ext(music_url)
            medias.append(
                Media(
                    id=f"{vid}_audio",
                    post_id=vid,
                    index=len(images) + 1,
                    type="audio",
                    url=music_url,
                    ext=ext if ext in {"mp3", "m4a", "aac", "wav", "ogg"} else "mp3",
                )
            )
        # cover as image if no media? skip
        if not medias and cover:
            ext = _guess_ext(cover)
            medias.append(Media(id=vid, post_id=vid, index=1, type="image", url=cover, ext=ext))

        if not medias:
            return None
        return Post(
            id=vid,
            permalink=permalink,
            username=username,
            caption=desc,
            datetime_iso=datetime_iso,
            media=medias,
        )
    except Exception:
        return None
