"""Normalise TikTok, Instagram and YouTube URLs to a stable key and a canonical URL."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class VideoRef:
    key: str  # "tiktok:<id>", "instagram:<code>", "youtube:<id>", or "tiktok:short:<code>" until resolved
    platform: str  # "tiktok", "instagram" or "youtube"
    url: str  # canonical URL
    resolved: bool = True  # False for TikTok short links (resolved at fetch time)


_TT_VIDEO = re.compile(
    r"^(?:www\.|m\.)?tiktok\.com/@(?P<user>[\w.-]*)/(?:video|photo)/(?P<id>\d+)", re.I
)
_TT_SHARE = re.compile(r"^(?:www\.)?tiktokv?\.com/(?:share/video|embed(?:/v2)?)/(?P<id>\d+)", re.I)
_TT_MOBILE = re.compile(r"^m\.tiktok\.com/v/(?P<id>\d+)", re.I)
_TT_SHORT = re.compile(r"^(?:(?:vm|vt)\.tiktok\.com|(?:www\.)?tiktok\.com/t)/(?P<code>[A-Za-z0-9]+)", re.I)
_IG_POST = re.compile(
    r"^(?:www\.)?instagram\.com/(?:(?!share/)[\w.]+/)?(?P<kind>p|reels?|tv)/(?P<code>[A-Za-z0-9_-]+)",
    re.I,
)

_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_HOST = re.compile(r"^(?:www\.|m\.|music\.)?youtube\.com$", re.I)
_YT_PATH = re.compile(r"^/(?:shorts|live|embed)/(?P<id>[A-Za-z0-9_-]{11})(?:/|$)")

_URL_IN_TEXT = re.compile(
    r"(?:https?://)?(?:[a-z0-9-]+\.)*(?:(?:tiktok|tiktokv|instagram|youtube)\.com|youtu\.be)/[^\s\"'<>)\],]+",
    re.I,
)


def key_for(platform: str, video_id: str) -> str:
    return f"{platform}:{video_id}"


def _strip(url: str) -> str:
    """Drop scheme, query and fragment so the patterns see host + path only."""
    u = url.strip()
    u = re.sub(r"^https?://", "", u, flags=re.I)
    u = re.split(r"[?#]", u, maxsplit=1)[0]
    return u


def youtube_id(url: str) -> str | None:
    """The 11-character video id from a YouTube watch, youtu.be, Shorts, live or embed URL.
    Other query parameters (list, index, t, si, pp) are ignored."""
    u = url.strip()
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    try:
        parts = urlsplit(u)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    vid = None
    if host == "youtu.be":
        vid = parts.path.strip("/").split("/")[0]
    elif _YT_HOST.match(host):
        if parts.path.rstrip("/") == "/watch":
            vid = (parse_qs(parts.query).get("v") or [""])[0]
        else:
            m = _YT_PATH.match(parts.path)
            vid = m.group("id") if m else None
    return vid if vid and _YT_ID.match(vid) else None


def youtube_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def normalise(url: str) -> VideoRef | None:
    """Return a VideoRef for a TikTok, Instagram or YouTube video URL, or None for anything else."""
    if not url or not isinstance(url, str):
        return None
    vid = youtube_id(url)
    if vid:
        return VideoRef(key_for("youtube", vid), "youtube", youtube_url(vid))
    u = _strip(url)

    m = _TT_VIDEO.match(u)
    if m:
        user = m.group("user") or "_"
        vid = m.group("id")
        kind = "photo" if "/photo/" in u.lower() else "video"
        return VideoRef(key_for("tiktok", vid), "tiktok", f"https://www.tiktok.com/@{user}/{kind}/{vid}")
    for pat in (_TT_SHARE, _TT_MOBILE):
        m = pat.match(u)
        if m:
            vid = m.group("id")
            return VideoRef(key_for("tiktok", vid), "tiktok", f"https://www.tiktok.com/@_/video/{vid}")
    m = _TT_SHORT.match(u)
    if m:
        code = m.group("code")
        host = u.split("/", 1)[0].lower()
        if host.endswith("tiktok.com") and host.split(".")[0] in ("vm", "vt"):
            short = f"https://{host}/{code}/"
        else:
            short = f"https://www.tiktok.com/t/{code}/"
        return VideoRef(f"tiktok:short:{code}", "tiktok", short, resolved=False)

    m = _IG_POST.match(u)
    if m:
        kind = m.group("kind").lower()
        kind = "reel" if kind.startswith("reel") else kind
        code = m.group("code")
        return VideoRef(key_for("instagram", code), "instagram", f"https://www.instagram.com/{kind}/{code}/")
    return None


def find_refs(text: str) -> list[VideoRef]:
    """Every recognisable post URL in free text, in order, without duplicate keys."""
    out: list[VideoRef] = []
    seen: set[str] = set()
    for m in _URL_IN_TEXT.finditer(text or ""):
        ref = normalise(m.group(0))
        if ref and ref.key not in seen:
            seen.add(ref.key)
            out.append(ref)
    return out
