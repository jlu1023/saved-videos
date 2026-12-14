"""Read a TikTok or Instagram data export, or a Google Takeout of YouTube playlists
(zip, folder or single file).

The JSON walk is generic: every string that is a post URL is collected with the nearest date
or timestamp, and labelled from the file name and the key path. Only saves, favourites, likes
and saved collections get a default batch; anything else (watch history, shares, liked
comments, messages) is labelled but not queued. YouTube saves come only from the Takeout
playlist CSV files (see takeout.py); YouTube links in JSON (watch history) are never queued.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import ids, takeout

DATE_KEYS = {"date", "timestamp", "time", "created_at", "create_time", "saved_at"}
# Lower number wins when the same video shows up under two labels in one export.
PRIORITY = {"collection": 0, "playlist": 0, "saved": 1, "favourites": 1, "watch-later": 1, "liked": 2,
            "likes": 2, "history": 9, "other": 9}
YOUTUBE_WATCH_LATER = {"watch later"}
YOUTUBE_LIKED = {"liked videos", "liked", "liked music"}


class ExportError(Exception):
    pass


@dataclass(frozen=True)
class Imported:
    ref: ids.VideoRef
    saved_at: str | None
    source: str  # e.g. tiktok-favourites, instagram-saved/Recipes, youtube-playlist/Cooking, tiktok-other
    batch: str | None  # default batch; None means "not a save, do not queue"
    rank: int = 9


def to_iso(value) -> str | None:
    """Unix seconds/ms or a date string -> 'YYYY-MM-DDTHH:MM:SSZ' (UTC)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, (int, float)):
        if value <= 0:
            return None
        if value > 1e12:
            value = value / 1000
        try:
            return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip().replace(" UTC", "")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
                return dt.replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                pass
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return None
    return None


def _own_date(d: dict) -> str | None:
    for k, v in d.items():
        if k.lower() in DATE_KEYS:
            iso = to_iso(v)
            if iso:
                return iso
    return None


def _nearest_date(ancestors: list[dict]) -> str | None:
    """Innermost dict first: its own date keys, then its dict children's date keys."""
    for d in reversed(ancestors):
        iso = _own_date(d)
        if iso:
            return iso
        for v in d.values():
            if isinstance(v, dict):
                iso = _own_date(v)
                if iso:
                    return iso
    return None


def _category(platform: str, label_path: str) -> str:
    p = label_path.lower()
    if platform == "youtube":  # YouTube saves come from the playlist CSVs, never from JSON
        return "history" if "history" in p else "other"
    if platform == "tiktok":
        if "itemfavoritelist" in p or "like list" in p or re.search(r"\blikes?\b", p):
            return "likes"
        if re.search(r"favou?rite", p) and "video" in p:
            return "favourites"
        return "other"
    if "comment" in p:
        return "other"
    if "saved_collections" in p:
        return "collection"
    if "saved_saved_media" in p or "saved_posts" in p:
        return "saved"
    if "likes_media_likes" in p or "liked_posts" in p:
        return "liked"
    return "other"


def _label(platform: str, category: str, collection: str | None) -> tuple[str, str | None]:
    if category == "collection":
        source = f"{platform}-saved/{collection}" if collection else f"{platform}-saved"
        return source, f"{platform}-saved"
    if category in ("other", "history"):
        return f"{platform}-{category}", None
    return f"{platform}-{category}", f"{platform}-{category}"


def _collection_header(item: dict) -> str | None:
    """Instagram saved_collections.json: a header row names the collection for the rows after it."""
    smd = item.get("string_map_data")
    if not isinstance(smd, dict):
        return None
    name = smd.get("Name")
    if isinstance(name, dict) and not name.get("href") and (
        item.get("title") == "Collection" or "Creation Time" in smd
    ):
        value = name.get("value")
        return str(value) if value else None
    return None


def _walk(node, file_label: str, keys: list[str], ancestors: list[dict], collection: str | None,
          out: list[Imported]) -> None:
    if isinstance(node, dict):
        anc = ancestors + [node]
        for k, v in node.items():
            _walk(v, file_label, keys + [str(k)], anc, collection, out)
    elif isinstance(node, list):
        current = collection
        for item in node:
            if isinstance(item, dict):
                header = _collection_header(item)
                if header is not None:
                    current = header
                    continue
            _walk(item, file_label, keys, ancestors, current, out)
    elif isinstance(node, str):
        ref = ids.normalise(node)
        if ref is None:
            return
        label_path = file_label + "/" + "/".join(keys)
        category = _category(ref.platform, label_path)
        source, batch = _label(ref.platform, category, collection)
        out.append(Imported(ref, _nearest_date(ancestors), source, batch, PRIORITY[category]))


def _documents(path: Path):
    """Yield (label, kind, text) for every JSON or CSV file in a zip, folder or single file."""
    if not path.exists():
        raise ExportError(f"Not found: {path}")
    html_seen = False
    found = False

    def kind_of(name: str) -> str | None:
        nonlocal html_seen
        low = name.lower()
        if low.endswith((".html", ".htm", ".txt")):
            html_seen = True
        return "json" if low.endswith(".json") else "csv" if low.endswith(".csv") else None

    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for name in sorted(z.namelist()):
                kind = kind_of(name)
                if kind:
                    found = True
                    yield name, kind, z.read(name).decode("utf-8-sig", errors="replace")
    elif path.is_file():
        kind = kind_of(path.name)
        if kind or not html_seen:
            found = True
            yield path.name, kind or "json", path.read_text(encoding="utf-8-sig", errors="replace")
    else:
        for f in sorted(path.rglob("*")):
            kind = kind_of(f.name) if f.is_file() else None
            if kind:
                found = True
                yield f.relative_to(path).as_posix(), kind, f.read_text(encoding="utf-8-sig", errors="replace")
    if not found:
        hint = " It looks like an HTML or TXT export." if html_seen else ""
        raise ExportError(
            f"No JSON files in {path}.{hint} Request the export again and choose JSON as the format"
            " (YouTube playlists from Google Takeout come as CSV)."
        )


def _youtube_playlist(pl: takeout.Playlist) -> list[Imported]:
    name = pl.title.strip().lower()
    if name in YOUTUBE_WATCH_LATER:
        category, source, batch = "watch-later", "youtube-watch-later", "youtube-watch-later"
    elif name in YOUTUBE_LIKED:
        category, source, batch = "liked", "youtube-liked", "youtube-liked"
    else:
        category, source, batch = "playlist", f"youtube-playlist/{pl.title}", "youtube-playlists"
    out = []
    for vid, when in pl.items:
        ref = ids.VideoRef(ids.key_for("youtube", vid), "youtube", ids.youtube_url(vid))
        out.append(Imported(ref, to_iso(when), source, batch, PRIORITY[category]))
    return out


def read_export(path) -> list[Imported]:
    """All post links in an export, one per video key (the most specific label wins)."""
    collected: list[Imported] = []
    for label, kind, text in _documents(Path(path)):
        if kind == "json":
            _walk(json.loads(text), label, [], [], None, collected)
        else:
            playlist = takeout.parse_playlist_csv(label, text)
            if playlist is not None:
                collected += _youtube_playlist(playlist)
    best: dict[str, Imported] = {}
    order: list[str] = []
    for item in collected:
        key = item.ref.key
        if key not in best:
            best[key] = item
            order.append(key)
        elif item.rank < best[key].rank:
            best[key] = item
    return [best[k] for k in order]
