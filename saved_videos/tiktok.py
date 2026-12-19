"""TikTok photo posts (slideshows), fetched logged out.

yt-dlp 2026.12.12 has no extractor for `/@user/photo/ID` ("Unsupported URL"), and on the same
post's `/video/ID` URL it returns only the soundtrack. So this module reads the post itself:
the `/@user/video/ID` page (the `/photo/ID` page carries no post data for a visitor) holds a
`__UNIVERSAL_DATA_FOR_REHYDRATION__` JSON block whose `webapp.video-detail` item has
`imagePost.images[].imageURL.urlList` (each image on a few CDN mirrors), `imagePost.title`,
`desc` and `contents[].desc` (the caption and any per-slide text), `author.uniqueId` and
`music`. Every image is downloaded (images.py) and sent to the card step like video frames.
The request uses the guest session (guest.py): no cookie file, no account.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from . import guest, images
from .fetch import Fetched, FetchError

PLATFORM = "tiktok"
REFERER = {"Referer": "https://www.tiktok.com/"}
_PHOTO = re.compile(r"tiktok\.com/@(?P<user>[\w.-]*)/photo/(?P<id>\d+)", re.I)
_DATA = re.compile(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S)
_ORIGINAL_SOUND = re.compile(r"^(?:original sound|original audio|som original|son original)\b", re.I)


def photo_ref(text: str) -> tuple[str, str] | None:
    """(user, id) of the first TikTok photo URL in text (a URL or an error message), else None."""
    m = _PHOTO.search(text or "")
    return (m.group("user") or "_", m.group("id")) if m else None


def page_url(user: str | None, post_id: str) -> str:
    """The page that carries a photo post's data for a visitor: its /video/ URL."""
    return f"https://www.tiktok.com/@{user or '_'}/video/{post_id}"


def photo_url(user: str | None, post_id: str) -> str:
    return f"https://www.tiktok.com/@{user or '_'}/photo/{post_id}"


def parse_item(html: str, post_id: str) -> dict:
    """The post's itemStruct from the page. Raises FetchError for missing or unavailable posts.
    Status codes as yt-dlp reads them: 10216 private post, 10222 private account, 10204 IP blocked."""
    m = _DATA.search(html or "")
    if not m:
        # A visitor normally gets the data block; a page without it is TikTok's challenge page.
        raise FetchError("bot check", "TikTok sent a challenge page instead of the post", PLATFORM)
    try:
        scope = json.loads(m.group(1)).get("__DEFAULT_SCOPE__") or {}
    except (json.JSONDecodeError, AttributeError) as e:
        raise FetchError("other", f"TikTok page data is not JSON: {e}", PLATFORM) from e
    detail = scope.get("webapp.video-detail")
    if not isinstance(detail, dict):
        raise FetchError("other", "TikTok page has no post data", PLATFORM)
    status = detail.get("statusCode") or 0
    item = (detail.get("itemInfo") or {}).get("itemStruct") or {}
    if status in (10216, 10222):
        raise FetchError("private", "You do not have permission to view this post", PLATFORM)
    if status == 10204:
        raise FetchError("geo-blocked", "Your IP address is blocked from accessing this post", PLATFORM)
    if status != 0 or not item:
        raise FetchError("removed", f"Post not available, status code {status}", PLATFORM)
    if item.get("isContentClassified") and not (item.get("imagePost") or {}).get("images"):
        raise FetchError("login required", "This post may not be comfortable for some audiences. Log in for access",
                         PLATFORM)
    if str(item.get("id") or post_id) != str(post_id):
        raise FetchError("other", f"TikTok returned a different post ({item.get('id')})", PLATFORM)
    return item


def image_urls(item: dict) -> list[list[str]]:
    """Per image, the mirror URLs to try, in slide order."""
    out = []
    for img in (item.get("imagePost") or {}).get("images") or []:
        urls = [u for u in ((img or {}).get("imageURL") or {}).get("urlList") or [] if isinstance(u, str) and u]
        if urls:
            out.append(urls)
    return out


def caption(item: dict) -> str:
    """Title, caption and per-slide text (each once), then the music if it is a named track."""
    parts: list[str] = []
    title = str((item.get("imagePost") or {}).get("title") or "").strip()
    if title:
        parts.append(title)
    texts = [c.get("desc") for c in item.get("contents") or [] if isinstance(c, dict)]
    if not any(texts):
        texts = [item.get("desc")]
    for t in texts:
        t = str(t or "").strip()
        if t and t not in parts:
            parts.append(t)
    music = item.get("music") or {}
    track = str(music.get("title") or "").strip()
    if track and not _ORIGINAL_SOUND.match(track):
        by = str(music.get("authorName") or "").strip()
        parts.append(f"Music: {track}" + (f" ({by})" if by else ""))
    return "\n\n".join(parts)


def fetch_photo(user: str | None, post_id: str, out_dir: Path, http=None) -> Fetched:
    """A photo post: caption and every slide, saved under out_dir/images/."""
    http = http or guest.session()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    r = guest.get(http, page_url(user, post_id), PLATFORM, headers=REFERER)
    if r.status_code == 429:
        raise FetchError("rate-limited", "HTTP Error 429: Too Many Requests", PLATFORM)
    if urlsplit(str(getattr(r, "url", "") or "")).path.startswith("/login"):
        raise FetchError("login required", "TikTok is requiring login for access to this content", PLATFORM)
    if r.status_code == 404:
        raise FetchError("removed", "HTTP Error 404: post not found", PLATFORM)
    if r.status_code != 200:
        raise FetchError("other", f"TikTok answered HTTP {r.status_code}", PLATFORM)
    item = parse_item(r.text, post_id)
    urls = image_urls(item)
    if not urls:
        raise FetchError("other", "not a photo post: no images in the post data", PLATFORM)
    saved = images.download(http, urls, out_dir, PLATFORM, headers=REFERER)
    if not saved:
        raise FetchError("other", f"none of the {len(urls)} images could be downloaded", PLATFORM)
    handle = ((item.get("author") or {}).get("uniqueId") or user or "").strip() or None
    return Fetched(
        video_id=str(post_id),
        url=photo_url(handle, post_id),
        caption=caption(item),
        uploader=handle,
        duration=None,
        video_path=None,
        subtitle_path=None,
        images=saved,
    )
