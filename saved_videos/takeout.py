"""YouTube playlists from a Google Takeout export ("YouTube and YouTube Music" folder, CSV).

Two layouts are known (checked 14 Dec 2026 against Google's Data Portability schema reference
and reports from people importing Takeout files):

- current: `playlists/<title>-videos.csv` with the columns `Video ID,Playlist Video Creation
  Timestamp` (ISO 8601), one file per playlist, plus `playlists/playlists.csv` holding each
  playlist's metadata (titles, visibility; no video ids, so it yields nothing here);
- older: `playlists/<title>.csv` with a header block (Playlist Id, Channel Id, Time Created,
  Time Updated, Title, Description, Visibility), a blank line, then `Video Id,Time Added` rows.

Header text follows the Takeout language and file names vary (`-videos`, `-Videos`, `-video`,
` videos`), so a playlist is recognised by shape, not by header text: a block of at most three
columns, one of which holds 11-character video ids. Comments, subscriptions and uploads are
wider tables or carry no video ids. Nothing under a history folder is ever read: watch history
is not imported.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
ID_HEADER = re.compile(r"^video[\s_-]*id$", re.I)
TITLE_HEADER = re.compile(r"^title$", re.I)
DATE_VALUE = re.compile(r"^\d{4}-\d{2}-\d{2}")
SKIP_DIRS = re.compile(r"history|comment|subscription|chat|music.library|music.uploads|video.metadata", re.I)
NAME_SUFFIX = re.compile(r"(?:-| )videos?$", re.I)
MAX_COLUMNS = 3
MIN_ID_SHARE = 0.8  # share of a column's values that must look like video ids


@dataclass
class Playlist:
    title: str
    items: list[tuple[str, str | None]] = field(default_factory=list)  # (video id, raw time added)


def title_from_name(name: str) -> str:
    """'Cooking ideas-videos.csv' -> 'Cooking ideas' (one suffix only; the old layout has none)."""
    stem = PurePosixPath(name.replace("\\", "/")).name
    stem = re.sub(r"\.csv$", "", stem, flags=re.I).strip()
    return NAME_SUFFIX.sub("", stem, count=1).strip() or stem


def _blocks(text: str) -> list[list[list[str]]]:
    """CSV rows split into blocks at blank rows, cells trimmed."""
    blocks: list[list[list[str]]] = [[]]
    for row in csv.reader(io.StringIO(text.lstrip("﻿"))):
        cells = [c.strip() for c in row]
        if not any(cells):
            if blocks[-1]:
                blocks.append([])
            continue
        blocks[-1].append(cells)
    return [b for b in blocks if b]


def _id_column(block: list[list[str]]) -> tuple[int, bool] | None:
    """(column index, has header row) of the video-id column, or None."""
    width = max(len(r) for r in block)
    if width > MAX_COLUMNS:
        return None
    head = block[0]
    for i, cell in enumerate(head):
        if ID_HEADER.match(cell):
            return i, True
    for has_header in (True, False):
        rows = block[1:] if has_header else block
        for i in range(width):
            values = [r[i] for r in rows if i < len(r) and r[i]]
            if values and sum(bool(VIDEO_ID.match(v)) for v in values) / len(values) >= MIN_ID_SHARE:
                if has_header and VIDEO_ID.match(head[i] if i < len(head) else ""):
                    continue  # the first row is data, not a header: try again without one
                return i, has_header
    return None


def _time_column(rows: list[list[str]], id_col: int) -> int | None:
    width = max((len(r) for r in rows), default=0)
    for i in range(width):
        if i == id_col:
            continue
        values = [r[i] for r in rows if i < len(r) and r[i]]
        if values and all(DATE_VALUE.match(v) for v in values):
            return i
    return None


def _block_title(block: list[list[str]]) -> str | None:
    """The older layout's header block names the playlist in its Title column."""
    if len(block) < 2:
        return None
    for i, cell in enumerate(block[0]):
        if TITLE_HEADER.match(cell) and i < len(block[1]) and block[1][i]:
            return block[1][i]
    return None


def parse_playlist_csv(name: str, text: str) -> Playlist | None:
    """A Playlist if this CSV is a YouTube playlist export, else None."""
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if any(SKIP_DIRS.search(p) for p in parts[:-1]):
        return None
    blocks = _blocks(text)
    title = None
    for block in blocks:
        found = _id_column(block)
        if found is None:
            title = title or _block_title(block)
            continue
        col, has_header = found
        rows = block[1:] if has_header else block
        tcol = _time_column(rows, col)
        items = []
        for r in rows:
            vid = r[col] if col < len(r) else ""
            if VIDEO_ID.match(vid):
                when = r[tcol] if tcol is not None and tcol < len(r) and r[tcol] else None
                items.append((vid, when))
        if not items:
            return None
        return Playlist(title or title_from_name(name), items)
    return None
