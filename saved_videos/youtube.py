"""YouTube with yt-dlp, gently: metadata and subtitles without downloading the video, audio
only when there are no subtitles, and a small video copy only for Shorts that need frames.

No cookies are ever passed for YouTube: private lists (Watch Later, Liked) come in through the
Chrome harvest instead. A bot or consent wall stops the YouTube part of the run (fetch.py).

yt-dlp 2026.12.12 needs an external JavaScript runtime to solve YouTube's player challenges
(without one it warns that "some formats may be missing"). Only deno is enabled by default and
it is not installed here, so node is enabled when `node --version` works. Node also needs the
`yt-dlp-ejs` package (pinned in requirements.txt) for the solver scripts.
"""

from __future__ import annotations

import functools
import logging
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import ids
from .extract import AUDIO_EXTS, SUB_EXTS, VIDEO_EXTS, subtitles_to_text
from .fetch import Fetched, FetchError, _Logger, classify_error

log = logging.getLogger("saved_videos.youtube")

SHORT_MAX_S = 180  # Shorts are 3 minutes or less; only they get frames
PRIVATE_LISTS = {"WL": "Watch Later", "LL": "Liked videos", "LM": "Liked music"}
_HOST = re.compile(r"^(?:www\.|m\.|music\.)?youtube\.com$", re.I)
_LIST_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_DEFAULT = object()


def node_runtime(run=subprocess.run) -> dict | None:
    """{'node': {}} for yt-dlp's js_runtimes when `node --version` works, else None."""
    try:
        p = run(["node", "--version"], capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return {"node": {}} if p.returncode == 0 and (p.stdout or "").strip().startswith("v") else None


@functools.lru_cache(maxsize=1)
def _runtimes() -> dict | None:
    rt = node_runtime()
    if rt is None:
        log.info("node not found: yt-dlp falls back to its default JavaScript runtime (deno)")
    return rt


def _base(runtimes) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
        "logger": _Logger(),
    }
    if runtimes:
        opts["js_runtimes"] = runtimes
    return opts


def options(out_dir: Path, runtimes) -> dict:
    """One extraction, then either a subtitles-only pass or an audio-only download."""
    return {
        **_base(runtimes),
        "outtmpl": {"default": str(Path(out_dir) / "audio.%(ext)s"), "subtitle": str(Path(out_dir) / "subs.%(ext)s")},
        "skip_download": True,
        # Used only if there are no subtitles. Original-language track first (auto-dubbed
        # tracks exist), then the smallest bitrate: whisper does not need more.
        "format": "ba/b",
        "format_sort": ["lang", "+abr", "+size"],
        "subtitlesformat": "vtt/srt/best",
    }


def subtitle_params(lang: str) -> dict:
    # yt-dlp matches subtitleslangs as regular expressions.
    return {"skip_download": True, "writesubtitles": True, "writeautomaticsub": True,
            "subtitleslangs": [re.escape(lang)]}


AUDIO_PARAMS = {"skip_download": False, "writesubtitles": False, "writeautomaticsub": False}


def _base_lang(code: str | None) -> str:
    return (code or "").split("-")[0].lower()


def choose_subtitles(info: dict) -> tuple[str, bool] | None:
    """(language key, is_automatic): manual subtitles first (original language, then English,
    then any), then auto-captions in the original language, then English auto-captions."""
    manual = {k: v for k, v in (info.get("subtitles") or {}).items() if v and k != "live_chat"}
    auto = {k: v for k, v in (info.get("automatic_captions") or {}).items() if v}
    orig = next((k[: -len("-orig")] for k in auto if k.endswith("-orig")), None) or info.get("language")

    if orig:
        for k in manual:
            if k == orig or _base_lang(k) == _base_lang(orig):
                return k, False
    for k in manual:
        if _base_lang(k) == "en":
            return k, False
    if manual:
        return next(iter(manual)), False
    if orig:
        for k in (f"{orig}-orig", orig):
            if k in auto:
                return k, True
    if "en" in auto:
        return "en", True
    return None


def _find(out_dir: Path, stem: str, exts) -> Path | None:
    for f in sorted(Path(out_dir).glob(f"{stem}*")):
        if f.suffix.lower() in exts and f.stat().st_size > 0:
            return f
    return None


def _usable_subtitles(out_dir: Path) -> Path | None:
    """The written subtitle file if it holds any text; an empty one is deleted."""
    path = _find(out_dir, "subs", SUB_EXTS)
    if path is None:
        return None
    if subtitles_to_text(path.read_text(encoding="utf-8", errors="replace")):
        return path
    path.unlink()
    return None


def _caption(info: dict) -> str:
    parts = [(info.get("title") or "").strip(), (info.get("description") or "").strip()]
    return "\n\n".join(p for p in parts if p)


def _chapters(info: dict) -> list[dict]:
    return [{"start": c.get("start_time"), "title": c["title"].strip()}
            for c in info.get("chapters") or [] if isinstance(c, dict) and (c.get("title") or "").strip()]


def _error(e: Exception) -> FetchError:
    msg = str(e)
    return FetchError(classify_error(msg), msg, "youtube")


def fetch(url: str, out_dir: Path, ydl_cls=None, runtimes=_DEFAULT) -> Fetched:
    if ydl_cls is None:
        from yt_dlp import YoutubeDL as ydl_cls
    runtimes = _runtimes() if runtimes is _DEFAULT else runtimes
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        with ydl_cls(options(out_dir, runtimes)) as ydl:
            info = ydl.extract_info(url, download=False, process=False)
            if not info:
                raise FetchError("other", "yt-dlp returned nothing", "youtube")
            subs = audio = None
            choice = choose_subtitles(info)
            if choice:
                ydl.params.update(subtitle_params(choice[0]))
                ydl.process_ie_result(info, download=True)
                subs = _usable_subtitles(out_dir)
            if subs is None:
                ydl.params.update(AUDIO_PARAMS)
                ydl.process_ie_result(info, download=True)
                audio = _find(out_dir, "audio.", AUDIO_EXTS + VIDEO_EXTS)
                if audio is None:
                    raise FetchError("other", "no subtitles and no audio downloaded", "youtube")
    except FetchError:
        raise
    except Exception as e:  # yt-dlp raises DownloadError / ExtractorError subclasses
        raise _error(e) from e
    vid = str(info.get("id") or ids.youtube_id(url) or "")
    return Fetched(
        video_id=vid,
        url=ids.youtube_url(vid) if vid else url,
        caption=_caption(info),
        uploader=info.get("channel") or info.get("uploader") or info.get("uploader_id"),
        duration=info.get("duration"),
        video_path=None,
        subtitle_path=subs,
        audio_path=audio,
        chapters=_chapters(info),
    )


def is_short(duration) -> bool:
    return bool(duration) and duration <= SHORT_MAX_S


def fetch_video(url: str, out_dir: Path, ydl_cls=None, runtimes=_DEFAULT) -> Path | None:
    """A small copy of the video (about 480p, video only), for frames."""
    if ydl_cls is None:
        from yt_dlp import YoutubeDL as ydl_cls
    runtimes = _runtimes() if runtimes is _DEFAULT else runtimes
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        **_base(runtimes),
        "outtmpl": {"default": str(out_dir / "video.%(ext)s")},
        "skip_download": False,
        "format": "bv/b/w*",
        "format_sort": ["res:480", "+size"],
    }
    try:
        with ydl_cls(opts) as ydl:
            ydl.extract_info(url, download=True)
    except Exception as e:
        raise _error(e) from e
    return _find(out_dir, "video.", VIDEO_EXTS)


def short_video_getter(url: str, out_dir: Path, duration, ydl_cls=None):
    """For extract: a callable that fetches a small video copy, or None unless it is a Short.
    A failed download just means no frames, except a bot wall or rate limit, which stops."""
    if not is_short(duration):
        return None

    def get() -> Path | None:
        try:
            return fetch_video(url, out_dir, ydl_cls=ydl_cls)
        except FetchError as e:
            if e.stops_platform:
                raise
            log.info("no video copy for frames (%s): %s", url, e.short())
            return None

    return get


def playlist_id(url: str) -> str | None:
    """The list id of a YouTube playlist URL (playlist?list= or watch?v=..&list=), else None."""
    u = url.strip()
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    try:
        parts = urlsplit(u)
    except ValueError:
        return None
    if not _HOST.match(parts.hostname or "") or parts.path.rstrip("/") not in ("/playlist", "/watch"):
        return None
    pid = (parse_qs(parts.query).get("list") or [""])[0]
    return pid if _LIST_ID.match(pid) else None


def list_playlist(url: str, ydl_cls=None, runtimes=_DEFAULT) -> list[str]:
    """Video URLs in a public or unlisted YouTube playlist (flat extraction, no cookies)."""
    pid = playlist_id(url)
    if not pid:
        raise ValueError("Not a YouTube playlist URL (https://www.youtube.com/playlist?list=...)")
    if pid in PRIVATE_LISTS:
        raise ValueError(f"{PRIVATE_LISTS[pid]} is private and this tool never sends YouTube cookies. "
                         "Open it in Chrome and collect the links with harvest/harvest.js instead.")
    if ydl_cls is None:
        from yt_dlp import YoutubeDL as ydl_cls
    runtimes = _runtimes() if runtimes is _DEFAULT else runtimes
    opts = {**_base(runtimes), "extract_flat": "in_playlist", "noplaylist": False}
    try:
        with ydl_cls(opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/playlist?list={pid}", download=False)
    except Exception as e:
        raise _error(e) from e
    urls = []
    for entry in (info or {}).get("entries") or []:
        if not entry:
            continue
        vid = str(entry.get("id") or "")
        if not _VIDEO_ID.match(vid):
            vid = ids.youtube_id(entry.get("url") or entry.get("webpage_url") or "")
        if vid:
            urls.append(ids.youtube_url(vid))
    return urls
