"""SQLite state: one row per video. Every step writes through transition(), which only
allows forward moves (plus retry), so re-running any step is safe."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .ids import VideoRef

STATUSES = ("queued", "fetched", "extracted", "carded", "failed", "filed", "dropped")
PENDING = ("queued", "fetched", "extracted")

# Allowed moves. Staying in the same state is always allowed (idempotent re-runs).
ALLOWED = {
    "queued": {"fetched", "failed"},
    "fetched": {"extracted", "failed", "queued"},
    "extracted": {"carded", "failed", "queued"},
    "carded": {"filed", "dropped"},
    "failed": {"queued"},
    "filed": set(),
    "dropped": set(),
}

FIELDS = (
    "platform", "url", "batch", "source", "saved_at", "status", "error", "caption", "uploader",
    "duration", "transcript", "transcript_source", "card_json", "keep", "topic", "chapters", "default_topic",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    key TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    platform TEXT NOT NULL,
    url TEXT NOT NULL,
    batch TEXT NOT NULL,
    source TEXT,
    saved_at TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    error TEXT,
    caption TEXT,
    uploader TEXT,
    duration REAL,
    transcript TEXT,
    transcript_source TEXT,
    card_json TEXT,
    keep INTEGER,
    topic TEXT,
    chapters TEXT,
    default_topic TEXT,
    added_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS videos_batch ON videos(batch, status);
"""

# Columns added after the first release, for databases created before them.
ADDED_COLUMNS = {
    "chapters": "TEXT",  # YouTube chapters, JSON [{"start": s, "title": t}]
    "default_topic": "TEXT",  # `add --topic`: the topic Claude files the card under unless unrelated
}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(videos)")}
    for col, kind in ADDED_COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE videos ADD COLUMN {col} {kind}")
    conn.commit()
    return conn


def _row(r: sqlite3.Row | None) -> dict | None:
    return dict(r) if r is not None else None


def get(conn: sqlite3.Connection, key: str) -> dict | None:
    return _row(conn.execute("SELECT * FROM videos WHERE key = ?", (key,)).fetchone())


def add(conn: sqlite3.Connection, ref: VideoRef, batch: str, source: str | None = None,
        saved_at: str | None = None, default_topic: str | None = None) -> bool:
    """Queue a video. Returns False if the key is already known (first batch wins, and so do its
    source and default topic)."""
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM videos").fetchone()[0]
    ts = now()
    cur = conn.execute(
        "INSERT OR IGNORE INTO videos (key, seq, platform, url, batch, source, saved_at, status,"
        " default_topic, added_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
        (ref.key, seq, ref.platform, ref.url, batch, source, saved_at, default_topic, ts, ts),
    )
    conn.commit()
    return cur.rowcount == 1


def update(conn: sqlite3.Connection, key: str, **fields) -> None:
    bad = set(fields) - set(FIELDS)
    if bad:
        raise ValueError(f"unknown fields: {sorted(bad)}")
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE videos SET {cols}, updated_at = ? WHERE key = ?",
                 (*fields.values(), now(), key))
    conn.commit()


def transition(conn: sqlite3.Connection, key: str, status: str, **fields) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    row = get(conn, key)
    if row is None:
        raise KeyError(key)
    current = row["status"]
    if status != current and status not in ALLOWED[current]:
        raise ValueError(f"{key}: cannot move from {current} to {status}")
    if status != "failed" and "error" not in fields:
        fields["error"] = None
    update(conn, key, status=status, **fields)


def rows(conn: sqlite3.Connection, batch: str | None = None, statuses=None) -> list[dict]:
    sql, args = "SELECT * FROM videos WHERE 1=1", []
    if batch is not None:
        sql += " AND batch = ?"
        args.append(batch)
    if statuses:
        sql += f" AND status IN ({','.join('?' * len(statuses))})"
        args.extend(statuses)
    return [dict(r) for r in conn.execute(sql + " ORDER BY seq", args)]


def pending(conn: sqlite3.Connection, batch: str | None = None, platform: str | None = None) -> list[dict]:
    out = rows(conn, batch, PENDING)
    if platform:
        out = [r for r in out if r["platform"] == platform]
    return out


def batches(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT batch FROM videos GROUP BY batch ORDER BY MIN(seq)")]


def counts(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for batch, status, n in conn.execute(
        "SELECT batch, status, COUNT(*) FROM videos GROUP BY batch, status ORDER BY MIN(seq)"
    ):
        out.setdefault(batch, {})[status] = n
    return out


def retry(conn: sqlite3.Connection, batch: str) -> int:
    cur = conn.execute(
        "UPDATE videos SET status = 'queued', error = NULL, updated_at = ? WHERE batch = ? AND status = 'failed'",
        (now(), batch),
    )
    conn.commit()
    return cur.rowcount


def rekey(conn: sqlite3.Connection, old: str, new: str, url: str) -> str | None:
    """Swap a provisional key (TikTok short link) for the real one. If the real key is already
    stored, the earlier row wins and the provisional row is deleted; returns None then."""
    if old == new:
        return new
    if get(conn, new) is not None:
        conn.execute("DELETE FROM videos WHERE key = ?", (old,))
        conn.commit()
        return None
    conn.execute("UPDATE videos SET key = ?, url = ?, updated_at = ? WHERE key = ?", (new, url, now(), old))
    conn.commit()
    return new
