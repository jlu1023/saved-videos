"""The batch note `<inbox_dir>/<batch>.md`, and reading the reviewer's edits back from it.

Before every re-render the existing note is parsed and its tick states and `topic::` values
are written to the store, so re-rendering never loses an edit.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from . import config, store
from .card import normalise_topic

MARKER = re.compile(r"^- \[(?P<tick>.)\] keep <!-- sv:(?P<key>[^\s>]+) -->\s*$")
TOPIC_LINE = re.compile(r"^topic::(?P<topic>.*)$")
PLATFORM_NAME = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube"}
SOURCE_LABEL = {
    "subtitles": "from subtitles",
    "whisper": "from whisper",
    "frames": "from frames",
    "images": "from images",
    "caption-only": "from caption only",
}


def british_date(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone()
    return f"{dt.day} {dt:%b %Y}"


def _one_line(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


def _detail(text: str) -> str:
    text = _one_line(text)
    if text.startswith("["):
        text = "\\" + text  # never let a detail look like a checkbox
    return text


def _channel(name: str) -> str:
    """A YouTube channel name as link text: one line, no square brackets, no em dashes."""
    name = _one_line(name).replace("[", "(").replace("]", ")")
    return re.sub(r"\s*\u2014\s*", " - ", name)


def source_line(row: dict, cut: str | None = None) -> str:
    platform = PLATFORM_NAME.get(row["platform"], row["platform"])
    if row["platform"] == "youtube":  # channel names, not @handles
        who = f"{_channel(row['uploader'])} on YouTube" if row.get("uploader") else "YouTube video"
    else:
        who = f"@{row['uploader']} on {platform}" if row.get("uploader") else f"{platform} post"
    parts = [f"[{who}]({row['url']})"]
    saved = british_date(row.get("saved_at"))
    if saved:
        parts.append(f"saved {saved}")
    label = SOURCE_LABEL.get(row.get("transcript_source") or "")
    if label:
        parts.append(label)
    if cut:
        parts.append(_one_line(cut))
    return " · ".join(parts)


def card_body(row: dict) -> list[str]:
    """The lines under the checkbox and topic: source, summary, details, Claude's suggestion."""
    card = json.loads(row["card_json"])
    lines = [source_line(row, card.get("cut")), _one_line(card.get("summary", ""))]
    lines += [f"- {_detail(d)}" for d in card.get("details") or [] if _one_line(d)]
    verdict = "keep" if card.get("keep") else "drop"
    reason = _one_line(card.get("reason", ""))
    lines.append(f"Claude: {verdict} ({reason})" if reason else f"Claude: {verdict}")
    return lines


def card_title(row: dict) -> str:
    title = _one_line(json.loads(row["card_json"]).get("title", "")) or row["key"]
    return title.lstrip("#").strip() or row["key"]


def render_card(row: dict) -> str:
    tick = "x" if row.get("keep") else " "
    lines = [
        f"### {card_title(row)}",
        f"- [{tick}] keep <!-- sv:{row['key']} -->",
        f"topic:: {row.get('topic') or 'Unsorted'}",
        *card_body(row),
    ]
    return "\n".join(lines) + "\n"


def render_batch(batch: str, rows: list[dict], topic_note_hint: str = "topics/<Topic>/Saved videos.md") -> str:
    cards = [r for r in rows if r["status"] == "carded" and r.get("card_json")]
    failed = [r for r in rows if r["status"] == "failed"]
    waiting = [r for r in rows if r["status"] in store.PENDING]

    counts = [f"{len(cards)} card{'s' if len(cards) != 1 else ''}"]
    if failed:
        counts.append(f"{len(failed)} couldn't fetch")
    if waiting:
        counts.append(f"{len(waiting)} still to process")
    now = datetime.now().astimezone()
    out = [
        "---",
        "type: saved-videos-inbox",
        f"batch: {batch}",
        "---",
        f"# Saved videos: {batch}",
        "",
        f"Ticked = file it into `{topic_note_hint}`. Unticked = drop it. "
        "Edit `topic::` to file a card somewhere else. "
        f"When you're done, run `file {batch}`.",
        "",
        f"{', '.join(counts)}. Updated {now.day} {now:%b %Y %H:%M}.",
        "",
    ]
    groups: dict[str, list[dict]] = {}
    for r in cards:
        groups.setdefault(r.get("topic") or "Unsorted", []).append(r)
    for topic in sorted(groups, key=str.lower):
        out += [f"## {topic}", ""]
        for r in groups[topic]:
            out += [render_card(r)]
    if failed:
        out += ["## Couldn't fetch", ""]
        for r in failed:
            out.append(f"- [{r['key']}]({r['url']}): {_one_line(r.get('error') or 'unknown error')}")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def parse_note(text: str) -> dict[str, dict]:
    """{key: {"keep": bool, "topic": str or None}} from a batch note the reviewer may have edited."""
    found: dict[str, dict] = {}
    current = None
    for line in text.splitlines():
        m = MARKER.match(line.strip())
        if m:
            current = m.group("key")
            found[current] = {"keep": m.group("tick") in "xX", "topic": None}
            continue
        if line.startswith("### ") or line.startswith("## "):
            current = None
            continue
        t = TOPIC_LINE.match(line.strip())
        if t and current and found[current]["topic"] is None:
            found[current]["topic"] = t.group("topic").strip() or None
    return found


def sync_edits(conn, cfg: config.Config, batch: str, topics: list[str] | None = None) -> int:
    """Copy tick and topic edits from the existing note into the store. Returns rows changed."""
    path = cfg.batch_note(batch)
    if not path.exists():
        return 0
    topics = topics if topics is not None else config.topics(cfg)
    changed = 0
    for key, edit in parse_note(path.read_text(encoding="utf-8")).items():
        row = store.get(conn, key)
        if row is None or row["status"] != "carded" or row["batch"] != batch:
            continue
        fields = {}
        if int(edit["keep"]) != (row["keep"] or 0):
            fields["keep"] = int(edit["keep"])
        if edit["topic"] and edit["topic"] != row["topic"]:  # unchanged lines keep their spelling
            topic = normalise_topic(edit["topic"], topics)
            if topic != row["topic"]:
                fields["topic"] = topic
        if fields:
            store.update(conn, key, **fields)
            changed += 1
    return changed


def write_batch_note(conn, cfg: config.Config, batch: str, topics: list[str] | None = None):
    sync_edits(conn, cfg, batch, topics)
    path = cfg.batch_note(batch)
    config.atomic_write(path, render_batch(batch, store.rows(conn, batch), cfg.topic_note_hint()))
    return path
