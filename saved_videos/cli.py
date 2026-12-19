"""Command line: add, import, run, status, file, retry, export."""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

from . import card, config, export, extract, fetch, filing, ids, importers, render, store, youtube

log = logging.getLogger("saved_videos")
BATCH_NAME = re.compile(r"^[\w][\w .()-]{0,79}$")
MAX_CARD_STREAK = 3  # stop the run after this many card failures in a row


def _batch(name: str) -> str:
    if not BATCH_NAME.match(name) or name.strip() != name:
        raise SystemExit(f"Batch names use letters, digits, spaces, '-', '_', '.' and brackets: {name!r}")
    return name


def _setup_logging(cfg: config.Config) -> None:
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(cfg.logs_dir / "run.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    root = logging.getLogger("saved_videos")
    for old in list(root.handlers):
        root.removeHandler(old)
        old.close()
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)


# ---------- add / import ----------

def _queue(conn, refs, batch, source, default_topic=None) -> tuple[int, int]:
    new = known = 0
    for ref in refs:
        if store.add(conn, ref, batch=batch, source=source, default_topic=default_topic):
            new += 1
        else:
            known += 1
    return new, known


def _default_topic(cfg, name: str | None) -> str | None:
    """`add --topic`, spelt like an existing topic folder when one matches."""
    if name is None:
        return None
    if not name.strip():
        raise SystemExit("--topic needs a name, for example --topic Philosophy")
    return card.normalise_topic(name, config.topics(cfg), title_case=False)


def cmd_add(conn, cfg, args, echo=print) -> int:
    batch = _batch(args.batch)
    topic = _default_topic(cfg, getattr(args, "topic", None))
    refs: list[ids.VideoRef] = []
    unknown: list[str] = []
    for u in args.urls:
        ref = ids.normalise(u)
        (refs.append(ref) if ref else unknown.append(u))
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8-sig")
        found = ids.find_refs(text)
        refs += found
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and not ids.find_refs(line):
                unknown.append(line)
    source = args.source
    if args.playlist:
        try:
            if youtube.playlist_id(args.playlist):
                urls = youtube.list_playlist(args.playlist)
            else:
                urls = fetch.list_collection(args.playlist)
        except ValueError as e:
            echo(str(e))
            return 1
        except fetch.FetchError as e:
            echo(f"Couldn't list that playlist ({e.short()}).")
            return 1
        refs += [r for r in (ids.normalise(u) for u in urls) if r]
        source = source or "playlist"
    if not refs and not unknown:
        echo("Nothing to add: give URLs, --file or --playlist.")
        return 1
    new, known = _queue(conn, refs, batch, source or "manual", topic)
    echo(f"Queued {new} new in batch '{batch}'" + (f", default topic {topic}." if topic else "."))
    if known:
        echo(f"{known} already known (the first batch keeps them).")
    if unknown:
        echo(f"{len(unknown)} not recognised as TikTok, Instagram or YouTube videos:")
        for u in unknown[:10]:
            echo(f"  {u}")
        if any(youtube.playlist_id(u) for u in unknown):
            echo("For a YouTube playlist use --playlist URL.")
    return 0


def cmd_import(conn, cfg, args, echo=print) -> int:
    try:
        items = importers.read_export(args.path)
    except importers.ExportError as e:
        echo(str(e))
        return 1
    override = _batch(args.batch) if args.batch else None
    queued: Counter = Counter()
    known: Counter = Counter()
    skipped: Counter = Counter()
    for item in items:
        if item.batch is None:
            skipped[item.source] += 1
            continue
        batch = override or item.batch
        if store.add(conn, item.ref, batch=batch, source=item.source, saved_at=item.saved_at):
            queued[batch] += 1
        else:
            known[batch] += 1
    for batch in sorted(set(queued) | set(known)):
        extra = f", {known[batch]} already known" if known[batch] else ""
        echo(f"{batch}: queued {queued[batch]}{extra}")
    if skipped:
        echo("Not queued (not saves or likes): " + ", ".join(f"{n} from {s}" for s, n in sorted(skipped.items())))
    if not queued and not known:
        echo("No saved or liked posts found in that export.")
    return 0


# ---------- run ----------

def media_dir(cfg: config.Config, key: str) -> Path:
    return cfg.media_dir / re.sub(r"[^\w.-]", "_", key)


def _clear(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _stop_advice(e: fetch.FetchError) -> str:
    if e.kind == "bot check" and e.platform == "youtube":
        return (" YouTube asked for a bot check. This tool never sends YouTube cookies, so wait a few hours"
                " and run again.")
    if e.kind == "bot check":
        return " TikTok sent a challenge page instead of the post. Wait a few hours and run again."
    if e.platform == "instagram":
        return " Instagram limits logged-out visits: wait a few hours and run again."
    return " Try again later."


def run_queue(conn, cfg, batch=None, platform=None, limit=None, model=None, echo=print,
              fetcher=fetch.fetch, extractor=extract.extract, carder=card.make_card, sleep=time.sleep) -> dict:
    items = store.pending(conn, batch=batch, platform=platform)
    if limit:
        items = items[:limit]
    if not items:
        echo("Nothing to do.")
        return {}
    topics = config.topics(cfg)
    model = model or cfg.model
    stopped: set[str] = set()
    fetched_any = False
    totals: Counter = Counter()
    card_streak = 0  # card failures in a row; a usage limit fails every call
    for n, row in enumerate(items, 1):
        halt = False
        if row["platform"] in stopped:
            totals["skipped"] += 1
            continue
        key = row["key"]
        mdir = media_dir(cfg, key)
        stage = "fetch"
        tag = f"[{n}/{len(items)}] {key}"
        try:
            # A half-finished item whose media has gone (crash, cleanup) is fetched again.
            lost_video = row["status"] == "fetched" and not extract.has_media(mdir)
            lost_frames = (row["status"] == "extracted" and row["transcript_source"] in ("frames", "images")
                           and not extract.card_images(mdir, row["transcript_source"]))
            if lost_video or lost_frames:
                store.transition(conn, key, "queued")
                row["status"] = "queued"
            if row["status"] == "queued":
                if fetched_any:
                    fetch.pause(row["platform"], sleep=sleep)
                fetched_any = True
                got = fetcher(row["url"], mdir, row["platform"], cookies=cfg.cookies_path)
                if row["platform"] == "tiktok" and key.startswith("tiktok:short:") and got.video_id:
                    real = ids.normalise(got.url) or ids.VideoRef(
                        ids.key_for("tiktok", got.video_id), "tiktok", got.url)
                    new_key = store.rekey(conn, key, real.key, real.url)
                    if new_key is None:
                        echo(f"{tag}: same video as {real.key}, already queued; skipped")
                        _clear(mdir)
                        totals["duplicate"] += 1
                        continue
                    new_dir = media_dir(cfg, new_key)
                    _clear(new_dir)
                    mdir.rename(new_dir)
                    key, mdir = new_key, new_dir
                    tag = f"[{n}/{len(items)}] {key}"
                store.transition(conn, key, "fetched", caption=got.caption, uploader=got.uploader,
                                 duration=got.duration,
                                 chapters=json.dumps(got.chapters, ensure_ascii=False) if got.chapters else None)
                row = store.get(conn, key)
            if row["status"] == "fetched":
                stage = "extract"
                extra = {}
                if row["platform"] == "youtube":  # a video copy for frames, only ever for a Short
                    extra["fetch_video"] = youtube.short_video_getter(row["url"], mdir, row["duration"])
                ex = extractor(mdir, row["duration"], model_path=cfg.whisper_model, **extra)
                store.transition(conn, key, "extracted", transcript=ex.transcript, transcript_source=ex.source)
                row = store.get(conn, key)
            if row["status"] == "extracted":
                stage = "card"
                frames = extract.card_images(mdir, row["transcript_source"])
                res = carder(row, topics, frames=frames, model=model, claude_cmd=[cfg.claude_bin], cwd=mdir)
                c = res.card
                store.transition(conn, key, "carded", card_json=json.dumps(c, ensure_ascii=False),
                                 keep=int(c["keep"]), topic=c["topic"])
                used = sum(res.usage.get(k, 0) for k in
                           ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                totals["input_tokens"] += used
                log.info("card %s usage %s", key, json.dumps(res.usage))
                _clear(mdir)  # only text is kept once a card exists
                totals["carded"] += 1
                card_streak = 0
                echo(f"{tag}: {c['title']} ({c['topic']}, {'keep' if c['keep'] else 'drop'},"
                     f" {row['transcript_source']}, {used} input tokens)")
        except fetch.FetchError as e:
            _clear(mdir)
            if e.stops_platform:
                stopped.add(row["platform"])
                echo(f"{tag}: {e.short()}")
                echo(f"Stopping the {row['platform']} run here; the rest stay queued." + _stop_advice(e))
                continue
            store.transition(conn, key, "failed", error=e.short())
            totals["failed"] += 1
            echo(f"{tag}: couldn't fetch ({e.short()})")
        except Exception as e:  # one bad item must not stop the run
            log.exception("%s failed at %s", key, stage)
            _clear(mdir)
            store.transition(conn, key, "failed", error=f"{stage}: {str(e)[:200]}")
            totals["failed"] += 1
            echo(f"{tag}: failed at {stage} ({str(e)[:200]})")
            if isinstance(e, card.CardError):
                card_streak += 1
                if card_streak >= MAX_CARD_STREAK:
                    halt = True
        render.write_batch_note(conn, cfg, row["batch"], topics)
        if halt:
            left = len(items) - n
            totals["skipped"] += left
            echo(f"Stopping: {MAX_CARD_STREAK} card failures in a row (usage limit or login?)."
                 f" {left} left queued. When Claude works again: retry the batch, then run.")
            break
    echo(f"Done: {totals['carded']} carded, {totals['failed']} failed"
         + (f", {totals['skipped']} left queued" if totals["skipped"] else "")
         + (f". Claude input tokens: {totals['input_tokens']}" if totals["carded"] else "") + ".")
    return dict(totals)


def cmd_run(conn, cfg, args, echo=print) -> int:
    run_queue(conn, cfg, batch=args.batch, platform=args.platform, limit=args.limit, model=args.model, echo=echo)
    return 0


# ---------- status / file / retry ----------

def cmd_status(conn, cfg, args, echo=print) -> int:
    echo(f"Settings: {cfg.source or 'defaults (no config.toml)'}")
    echo(f"Output folder: {cfg.output_dir}")
    counts = store.counts(conn)
    if not counts:
        echo("Nothing queued yet.")
        return 0
    cols = list(store.STATUSES)
    width = max(len("batch"), *(len(b) for b in counts))
    echo("batch".ljust(width) + "".join(c.rjust(11) for c in cols))
    for batch, c in counts.items():
        echo(batch.ljust(width) + "".join(str(c.get(s, 0)).rjust(11) for s in cols))
        note = cfg.batch_note(batch)
        if note.exists():
            echo(f"  note: {note}")
    return 0


def cmd_file(conn, cfg, args, echo=print) -> int:
    batch = _batch(args.batch)
    if not store.rows(conn, batch):
        echo(f"No batch called '{batch}'.")
        return 1
    rep = filing.file_batch(conn, cfg, batch)
    total = sum(rep.filed.values())
    echo(f"Filed {total} card{'s' if total != 1 else ''}, dropped {rep.dropped}.")
    for topic, n in sorted(rep.filed.items()):
        echo(f"  {n} -> {cfg.topic_note(topic)}")
    if rep.already_there:
        echo(f"  {rep.already_there} were already in their topic note (not added twice).")
    if rep.archived:
        echo(f"Batch note moved to {rep.archived}")
    if rep.pending:
        echo(f"{rep.pending} still queued; `run` will put them in a new note.")
    if rep.failed:
        echo(f"{rep.failed} couldn't be fetched; `retry {batch}` queues them again.")
    return 0


def cmd_retry(conn, cfg, args, echo=print) -> int:
    n = store.retry(conn, _batch(args.batch))
    echo(f"Requeued {n} failed item{'s' if n != 1 else ''} in '{args.batch}'.")
    return 0


def cmd_export(conn, cfg, args, echo=print) -> int:
    batch = None if args.all else _batch(args.batch)
    if batch and not store.rows(conn, batch):
        echo(f"No batch called '{batch}'.")
        return 1
    try:
        path, n = export.export(conn, cfg, batch, fmt=args.format, kept_only=args.kept_only, out=args.out)
    except export.ExportError as e:
        echo(str(e))
        return 1
    if path is None:
        echo("No " + ("kept " if args.kept_only else "") + "cards to export yet.")
        return 1
    echo(f"Exported {n} card{'s' if n != 1 else ''} to {path}")
    return 0


# ---------- entry point ----------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="saved_videos",
                                description="Turn saved TikToks, Instagram posts and YouTube videos into review cards.")
    p.add_argument("--config", help="settings file (default: config.toml in the repository, if present)")
    p.add_argument("--output-dir", "--vault", dest="output_dir",
                   help="folder the notes go in (default: output_dir in config.toml, else ./output)")
    p.add_argument("--data", help="data folder for the queue, logs and media (default: ./data)")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("add", help="queue links")
    a.add_argument("--batch", required=True)
    a.add_argument("urls", nargs="*")
    a.add_argument("--file", help="text file of links, one per line")
    a.add_argument("--source", help="label for where the links came from, e.g. chrome")
    a.add_argument("--playlist", help="public TikTok collection, or public or unlisted YouTube playlist URL")
    a.add_argument("--topic", help="file these under this topic unless a post is clearly unrelated"
                                   " (stored per item and given to Claude as the preferred topic)")
    a.set_defaults(func=cmd_add)

    i = sub.add_parser("import", help="read a TikTok or Instagram data export (JSON) or a YouTube Takeout")
    i.add_argument("path")
    i.add_argument("--batch")
    i.set_defaults(func=cmd_import)

    r = sub.add_parser("run", help="fetch, extract and card queued items")
    r.add_argument("--batch")
    r.add_argument("--limit", type=int)
    r.add_argument("--platform", choices=["tiktok", "instagram", "youtube"])
    r.add_argument("--model", help=f"claude model (default: claude_model in config.toml, else {config.DEFAULT_MODEL})")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("status", help="counts by batch and state")
    s.set_defaults(func=cmd_status)

    f = sub.add_parser("file", help="file ticked cards, drop unticked, archive the note")
    f.add_argument("batch")
    f.set_defaults(func=cmd_file)

    t = sub.add_parser("retry", help="requeue failed items")
    t.add_argument("batch")
    t.set_defaults(func=cmd_retry)

    e = sub.add_parser("export", help="digest of cards grouped by topic, as html, docx or pdf")
    which = e.add_mutually_exclusive_group(required=True)
    which.add_argument("batch", nargs="?", help="batch to export")
    which.add_argument("--all", action="store_true", help="export every batch")
    e.add_argument("--format", choices=export.FORMATS, default="html", help="default html")
    e.add_argument("--kept-only", action="store_true", help="only cards ticked keep")
    e.add_argument("--out", help="file or folder to write (default: export_dir, normally <output_dir>/exports/)")
    e.set_defaults(func=cmd_export)
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    kw = {} if args.config is None else {"config_file": args.config}
    try:
        cfg = config.load(output_dir=args.output_dir, data=args.data, model=getattr(args, "model", None), **kw)
    except config.ConfigError as e:
        print(e, file=sys.stderr)
        return 2
    _setup_logging(cfg)
    conn = store.connect(cfg.db_path)
    try:
        return args.func(conn, cfg, args)
    finally:
        conn.close()
