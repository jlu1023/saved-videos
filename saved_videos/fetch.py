"""Download one post: small video, subtitles, caption, uploader.

TikTok videos go through yt-dlp (as a library); TikTok photo posts, which yt-dlp cannot read,
through tiktok.py; Instagram through instagram.py (logged out first); YouTube through its own
gentler path in youtube.py. The error classes and pacing here cover all of them."""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("saved_videos.fetch")

# Seconds between items, per platform.
PACING = {"tiktok": (3.0, 6.0), "instagram": (20.0, 40.0), "youtube": (3.0, 8.0)}

_RULES = [
    # YouTube's "Sign in to confirm you're not a bot" (often with a curly apostrophe), captchas
    # and consent pages: the whole session is blocked, not one video.
    ("bot check", r"not a bot|not a robot|captcha|unusual traffic|automated (?:queries|requests)"
                  r"|consent\.youtube\.com|before you continue to youtube"),
    ("private", r"this video is private|private (?:account|post|video)|do not have permission to view"
                r"|registered users who follow|account is private"),
    ("rate-limited", r"rate.?limit|too many requests|\b429\b"),
    # Instagram's "empty media response" is what an anonymous login wall looks like.
    ("login required", r"login|log in|registered users|restricted video|sign in|empty media response"
                       r"|members.only|join this channel"),
    ("geo-blocked", r"geo.?restrict|not available from your location|not available in your country"
                    r"|made this video available in your country|ip address is blocked"),
    ("image post", r"no video in this post|no video formats|/photo/|image post|photo post|slideshow"),
    ("removed", r"not available|unavailable|not found|\b404\b|removed|does not exist|deleted"
                r"|isn't available"),
]


class FetchError(Exception):
    def __init__(self, kind: str, message: str, platform: str):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.platform = platform

    @property
    def stops_platform(self) -> bool:
        """Rate limits and bot walls stop that platform's run; an Instagram login wall does too."""
        if self.kind in ("rate-limited", "bot check"):
            return True
        return self.platform == "instagram" and self.kind == "login required"

    def short(self) -> str:
        msg = re.sub(r"^ERROR:\s*", "", self.message.strip())
        msg = re.sub(r"\s*Use --cookies.*$", "", msg, flags=re.S)
        return f"{self.kind}: {msg[:200]}"


def classify_error(message: str) -> str:
    m = (message or "").lower()
    for kind, pattern in _RULES:
        if re.search(pattern, m):
            return kind
    return "other"


def pause(platform: str, sleep=time.sleep) -> float:
    lo, hi = PACING.get(platform, PACING["tiktok"])
    s = random.uniform(lo, hi)
    sleep(s)
    return s


class _Logger:
    def debug(self, msg):
        if not msg.startswith("[debug] "):
            log.debug(msg)

    def info(self, msg):
        log.debug(msg)

    def warning(self, msg):
        log.info(msg)

    def error(self, msg):
        log.info(msg)


@dataclass
class Fetched:
    video_id: str
    url: str
    caption: str
    uploader: str | None
    duration: float | None
    video_path: Path | None  # None for YouTube, which never downloads the video up front
    subtitle_path: Path | None
    audio_path: Path | None = None  # YouTube without subtitles: audio only, for whisper
    chapters: list[dict] | None = None  # YouTube: [{"start": seconds, "title": str}]
    images: list[Path] = field(default_factory=list)  # photo posts: every image, in order


class NoVideo(FetchError):
    """yt-dlp read the post but found no video in it (a photo post). Carries what it read."""

    def __init__(self, info: dict, platform: str):
        super().__init__("image post", "image post / no video", platform)
        self.info = info


def ydl_options(out_dir: Path, platform: str, cookies: Path | None) -> dict:
    opts = {
        "outtmpl": {"default": str(out_dir / "video.%(ext)s"), "subtitle": str(out_dir / "subs.%(ext)s")},
        # Smallest dimension around 540 (vertical video counts its width); one file with audio.
        "format": "b/bv*+ba/w",
        "format_sort": ["res:540", "+size"],
        "merge_output_format": "mp4",
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitlesformat": "vtt/srt/best",
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "retries": 3,
        "logger": _Logger(),
    }
    if platform == "instagram" and cookies is not None and Path(cookies).exists():
        opts["cookiefile"] = str(cookies)  # yt-dlp reads it; this code never opens it
    return opts


def _first_entry(info: dict) -> dict:
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            return info
        first = dict(entries[0])
        first.setdefault("description", info.get("description"))
        return first
    return info


def _uploader(info: dict, platform: str) -> str | None:
    if platform == "instagram":
        return info.get("channel") or info.get("uploader_id") or info.get("uploader")
    return info.get("uploader") or info.get("channel") or info.get("uploader_id")


def _is_video(path: Path) -> bool:
    return path.suffix.lower() in (".mp4", ".webm", ".mkv", ".mov", ".m4v")


def fetch(url: str, out_dir: Path, platform: str, cookies: Path | None = None, ydl_cls=None,
          http=None) -> Fetched:
    """One post into out_dir. `http` is the logged-out web session (guest.py) for TikTok photo
    posts and Instagram; `cookies` is only ever handed to yt-dlp, only for Instagram, and only
    after the logged-out ways have failed."""
    if platform == "youtube":  # never given the cookie file
        from . import youtube
        return youtube.fetch(url, out_dir, ydl_cls=ydl_cls)
    if platform == "instagram":
        from . import instagram
        return instagram.fetch(url, out_dir, cookies=cookies, ydl_cls=ydl_cls, http=http)
    if platform == "tiktok":
        return _tiktok(url, out_dir, ydl_cls, http)
    return fetch_ytdlp(url, out_dir, platform, cookies, ydl_cls)


def _tiktok(url: str, out_dir: Path, ydl_cls, http) -> Fetched:
    """Videos through yt-dlp; photo posts through tiktok.py. A photo post shows up as a /photo/
    URL, as a short link that yt-dlp resolves to one ("Unsupported URL: .../photo/ID"), or as a
    /video/ or share URL that yt-dlp reads as sound only (export files list photo posts so)."""
    from . import tiktok
    ref = tiktok.photo_ref(url)
    if ref is None:
        try:
            return fetch_ytdlp(url, out_dir, "tiktok", None, ydl_cls)
        except NoVideo as e:
            ref = (e.info.get("uploader") or "_", str(e.info.get("id") or ""))
        except FetchError as e:
            ref = tiktok.photo_ref(e.message) if e.kind == "image post" else None
            if ref is None:
                raise
        if not ref[1]:
            raise FetchError("image post", "image post / no video", "tiktok")
        for leftover in Path(out_dir).glob("video.*"):  # the soundtrack yt-dlp fetched
            leftover.unlink(missing_ok=True)
    return tiktok.fetch_photo(ref[0], ref[1], out_dir, http=http)


def fetch_ytdlp(url: str, out_dir: Path, platform: str, cookies: Path | None = None, ydl_cls=None) -> Fetched:
    """A video post through yt-dlp. Raises NoVideo when the post has no video."""
    if ydl_cls is None:
        from yt_dlp import YoutubeDL as ydl_cls
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        with ydl_cls(ydl_options(out_dir, platform, cookies)) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:  # yt-dlp raises DownloadError / ExtractorError subclasses
        msg = str(e)
        raise FetchError(classify_error(msg), msg, platform) from e
    if not info:
        raise FetchError("other", "yt-dlp returned nothing", platform)
    info = _first_entry(info)

    videos = [p for p in out_dir.glob("video.*") if _is_video(p) and p.stat().st_size > 0]
    if info.get("vcodec") == "none" or not videos:
        raise NoVideo(info, platform)
    subs = sorted(p for p in out_dir.glob("subs.*") if p.suffix.lower() in (".vtt", ".srt"))
    return Fetched(
        video_id=str(info.get("id") or ""),
        url=info.get("webpage_url") or url,
        caption=(info.get("description") or "").strip(),
        uploader=_uploader(info, platform),
        duration=info.get("duration"),
        video_path=videos[0],
        subtitle_path=subs[0] if subs else None,
    )


TIKTOK_COLLECTION = re.compile(r"^https?://www\.tiktok\.com/@[\w.-]+/collection/[^/?#]+-\d+/?(?:[?#]|$)")


def list_collection(url: str, ydl_cls=None) -> list[str]:
    """Video URLs in a public TikTok collection (yt-dlp tiktok:collection, flat extraction)."""
    if not TIKTOK_COLLECTION.match(url):
        raise ValueError("Not a TikTok collection URL (https://www.tiktok.com/@user/collection/name-123)")
    if ydl_cls is None:
        from yt_dlp import YoutubeDL as ydl_cls
    opts = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True, "logger": _Logger()}
    try:
        with ydl_cls(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        msg = str(e)
        raise FetchError(classify_error(msg), msg, "tiktok") from e
    urls = []
    for entry in (info or {}).get("entries") or []:
        if entry and (entry.get("url") or entry.get("webpage_url")):
            urls.append(entry.get("webpage_url") or entry.get("url"))
    return urls
