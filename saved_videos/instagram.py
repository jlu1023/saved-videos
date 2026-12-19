"""Instagram, logged out first: nothing goes through the user's account unless they choose to
make a cookies.txt, and then only after the logged-out ways have failed.

1. The public embed page, https://www.instagram.com/p/CODE/embed/captioned/ (one request, also
   for reels). Its `contextJSON` (a JSON string inside the page's script) holds
   `gql_data.shortcode_media`: `__typename` (GraphVideo, GraphImage or GraphSidecar), the caption
   (`edge_media_to_caption`), `owner.username`, `video_url` and `video_duration` for a video,
   `display_url` for a photo, `edge_sidecar_to_children` for a carousel, and
   `clips_music_attribution_info`. A video is downloaded from `video_url`; a photo or carousel
   becomes images (every item; a video item adds its cover), which go to the card step like
   frames.
2. When the embed page has no post data, or a video without a usable `video_url`: yt-dlp with
   no cookies (its logged-out GraphQL query).
3. Only if that fails and `data/cookies.txt` exists: yt-dlp with that file. The tool never opens
   it; yt-dlp reads it.

A redirect to the login page or HTTP 429 is Instagram's limit for logged-out visitors: it stops
the Instagram part of the run (fetch.FetchError.stops_platform), leaving the rest queued.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import guest, ids, images
from .fetch import Fetched, FetchError, fetch_ytdlp

log = logging.getLogger("saved_videos.instagram")

PLATFORM = "instagram"
EMBED = "https://www.instagram.com/p/{code}/embed/captioned/"
REFERER = {"Referer": "https://www.instagram.com/"}
FALLBACK_PAUSE = (5.0, 10.0)  # seconds between the embed page and a yt-dlp request for the same post
COOKIE_RETRY = ("login required", "private", "other")  # guest failures worth one try with cookies.txt
_CONTEXT = re.compile(r'"contextJSON"\s*:\s*"((?:[^"\\]|\\.)*)"')
_CODE = re.compile(r"instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv)/([A-Za-z0-9_-]+)", re.I)


@dataclass
class EmbedPost:
    code: str
    kind: str  # "video", "image" or "carousel"
    caption: str
    owner: str | None
    video_url: str | None = None  # a video, or a carousel made only of videos (its first)
    duration: float | None = None
    image_urls: list[str] = field(default_factory=list)  # a photo, every carousel item, a video's cover


def shortcode(url: str) -> str | None:
    m = _CODE.search(url or "")
    return m.group(1) if m else None


def _music(media: dict) -> str | None:
    info = media.get("clips_music_attribution_info") or {}
    song = str(info.get("song_name") or "").strip()
    if not song or info.get("uses_original_audio") or song.lower().startswith("original audio"):
        return None
    artist = str(info.get("artist_name") or "").strip()
    return f"Music: {song}" + (f" ({artist})" if artist else "")


def parse_embed(html: str) -> EmbedPost | None:
    """The post on an embed page, or None when the page carries no post data."""
    m = _CONTEXT.search(html or "")
    if not m:
        return None
    try:
        ctx = json.loads(json.loads('"' + m.group(1) + '"'))
    except (json.JSONDecodeError, TypeError):
        return None
    media = (ctx.get("gql_data") or {}).get("shortcode_media") if isinstance(ctx, dict) else None
    if not isinstance(media, dict):
        return None
    edges = (media.get("edge_media_to_caption") or {}).get("edges") or []
    caption = str(((edges[0] or {}).get("node") or {}).get("text") or "").strip() if edges else ""
    music = _music(media)
    if music:
        caption = f"{caption}\n\n{music}" if caption else music
    post = EmbedPost(code=str(media.get("shortcode") or ""), kind="image", caption=caption,
                     owner=(media.get("owner") or {}).get("username") or None)
    children = [e.get("node") for e in (media.get("edge_sidecar_to_children") or {}).get("edges") or []
                if isinstance(e, dict) and isinstance(e.get("node"), dict)]
    if children:
        post.kind = "carousel"
        post.image_urls = [c["display_url"] for c in children if c.get("display_url")]
        if all(c.get("is_video") for c in children) and children[0].get("video_url"):
            post.video_url = children[0]["video_url"]
            post.duration = children[0].get("video_duration")
    elif media.get("is_video") or media.get("__typename") == "GraphVideo":
        post.kind = "video"
        post.video_url = media.get("video_url") or None
        post.duration = media.get("video_duration")
        post.image_urls = [media["display_url"]] if media.get("display_url") else []
    elif media.get("display_url"):
        post.image_urls = [media["display_url"]]
    return post


def embed_post(code: str, http) -> EmbedPost | None:
    """Read the embed page. Raises FetchError for Instagram's logged-out limits (which stop the
    run); returns None when the page has nothing usable, so yt-dlp can try."""
    r = guest.get(http, EMBED.format(code=code), PLATFORM, headers=REFERER)
    if r.status_code == 429:
        raise FetchError("rate-limited", "HTTP Error 429: Too Many Requests (embed page)", PLATFORM)
    path = urlsplit(str(getattr(r, "url", "") or "")).path
    if path.startswith("/accounts/login") or path.startswith("/challenge"):
        raise FetchError("login required", "The embed page was redirected to the login page: Instagram's"
                         " limit for logged-out visitors", PLATFORM)
    if r.status_code != 200:
        log.info("embed page for %s answered HTTP %s", code, r.status_code)
        return None
    return parse_embed(r.text)


def _result(post: EmbedPost, url: str, **media) -> Fetched:
    ref = ids.normalise(url)
    return Fetched(video_id=post.code, url=ref.url if ref else url, caption=post.caption, uploader=post.owner,
                   duration=media.pop("duration", None), video_path=media.pop("video_path", None),
                   subtitle_path=None, **media)


def _from_embed(post: EmbedPost, url: str, out_dir: Path, http) -> Fetched | None:
    """The post's media from the embed page, or None to let yt-dlp try."""
    if post.video_url:
        video = out_dir / "video.mp4"
        if guest.save(http, post.video_url, video, PLATFORM, headers=REFERER):
            return _result(post, url, video_path=video, duration=post.duration)
        log.info("embed video for %s did not download", post.code)
        return None
    if post.kind == "video":
        return None  # no video URL on the embed page
    if not post.image_urls:
        return None
    saved = images.download(http, [[u] for u in post.image_urls], out_dir, PLATFORM, headers=REFERER)
    if not saved:
        raise FetchError("other", f"none of the {len(post.image_urls)} images could be downloaded", PLATFORM)
    return _result(post, url, images=saved)


def fetch(url: str, out_dir: Path, cookies: Path | None = None, ydl_cls=None, http=None,
          sleep=time.sleep) -> Fetched:
    code = shortcode(url)
    if not code:
        raise FetchError("other", f"not an Instagram post URL: {url}", PLATFORM)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    http = http or guest.session()
    post = embed_post(code, http)
    if post is not None:
        got = _from_embed(post, url, out_dir, http)
        if got is not None:
            return got
    sleep(random.uniform(*FALLBACK_PAUSE))
    try:
        got = fetch_ytdlp(url, out_dir, PLATFORM, None, ydl_cls)  # logged out: no cookie file
    except FetchError as e:
        jar = Path(cookies) if cookies is not None else None
        if not (jar and jar.exists() and e.kind in COOKIE_RETRY):
            raise
        log.info("%s: logged out failed (%s); trying the user's cookies.txt", code, e.short())
        got = fetch_ytdlp(url, out_dir, PLATFORM, jar, ydl_cls)
    if post is not None:
        got.caption = got.caption or post.caption
        got.uploader = got.uploader or post.owner
        got.duration = got.duration or post.duration
    return got
