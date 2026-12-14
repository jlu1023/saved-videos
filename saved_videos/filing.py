"""`file BATCH`: ticked cards go to `<topics_dir>/<Topic>/<topic_note_name>`, unticked ones are
recorded as dropped, and the batch note moves to `<archive_dir>/`."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config, render, store


@dataclass
class FileReport:
    filed: dict[str, int] = field(default_factory=dict)  # topic -> cards appended
    dropped: int = 0
    already_there: int = 0
    pending: int = 0
    failed: int = 0
    archived: Path | None = None
    notes: list[Path] = field(default_factory=list)


def marker(key: str) -> str:
    return f"<!-- sv:{key} -->"


def topic_block(row: dict) -> str:
    now = datetime.now()
    body = render.card_body(row)[:-1]  # drop the "Claude: keep (...)" line
    body[0] += f" · filed {now.day} {now:%b %Y}"
    return "\n".join([f"### {render.card_title(row)}", marker(row["key"]), *body]) + "\n"


def new_topic_note(topic: str) -> str:
    return f"---\ntype: saved-videos\ntopic: {topic}\n---\n# {topic}: saved videos\n"


def _append(path: Path, topic: str, rows: list[dict]) -> tuple[int, int]:
    text = path.read_text(encoding="utf-8") if path.exists() else new_topic_note(topic)
    added = skipped = 0
    for row in rows:
        if marker(row["key"]) in text:
            skipped += 1
            continue
        text = text.rstrip("\n") + "\n\n" + topic_block(row)
        added += 1
    if added:
        config.atomic_write(path, text)
    return added, skipped


def archive_target(cfg: config.Config, batch: str) -> Path:
    path = cfg.archive_note(batch)
    n = 2
    while path.exists():
        path = path.with_name(f"{batch} ({n}).md")
        n += 1
    return path


def file_batch(conn, cfg: config.Config, batch: str, topics: list[str] | None = None) -> FileReport:
    report = FileReport()
    render.sync_edits(conn, cfg, batch, topics)
    carded = store.rows(conn, batch, ["carded"])

    by_topic: dict[str, list[dict]] = {}
    for row in carded:
        if row["keep"]:
            by_topic.setdefault(row["topic"] or "Unsorted", []).append(row)
    for topic in sorted(by_topic):
        rows = by_topic[topic]
        path = cfg.topic_note(topic)
        added, skipped = _append(path, topic, rows)
        if added:
            report.filed[topic] = added
            report.notes.append(path)
        report.already_there += skipped
        for row in rows:
            store.transition(conn, row["key"], "filed")
    for row in carded:
        if not row["keep"]:
            store.transition(conn, row["key"], "dropped")
            report.dropped += 1

    rest = store.rows(conn, batch)
    report.pending = sum(r["status"] in store.PENDING for r in rest)
    report.failed = sum(r["status"] == "failed" for r in rest)

    note = cfg.batch_note(batch)
    if note.exists():
        target = archive_target(cfg, batch)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(note, target)
        report.archived = target
    return report
