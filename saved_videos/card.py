"""One headless `claude -p` call per video, on your own Claude Code login (OAuth, so no --bare).

The flags strip Claude Code's per-call overhead: no settings sources (so no plugins, hooks or
memory), no MCP servers, no skills, no built-in tools unless frames need Read, and a short
custom system prompt. Measured on 13 Dec 2026 (sonnet): about 39,000 input tokens per call
with the defaults; with these flags about 2,100 for a text card and 8,500 for a 5-frame card.
`--setting-sources ""` stops the plugin SessionStart hooks; `--tools ""` drops ~25,000 tokens of
tool definitions.

Photo posts (TikTok slideshows, Instagram photos and carousels) have no transcript: every image
goes to Claude in the same call, through the Read tool, like video frames.

Videos over 10 minutes (YouTube, mostly) also get their chapter titles and up to 10 key points.
A transcript longer than MAX_TRANSCRIPT_CHARS (about an hour of speech) is cut between words,
and the card records how much of the video it covers.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .extract import WHISPER_MAX_S

MAX_TRANSCRIPT_CHARS = 48000  # about an hour of speech, about 12,000 tokens
MAX_CAPTION_CHARS = 4000
LONG_VIDEO_S = 600  # over 10 minutes: chapters and up to 10 key points
MAX_LONG_DETAILS = 10
MAX_CHAPTERS = 60
TIMEOUT_S = 300
TIMEOUT_PER_IMAGE_S = 10  # added for each frame or image Claude reads
PLATFORM_NAME = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube"}

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "maxLength": 60},
        "topic": {"type": "string"},
        "summary": {"type": "string"},
        "details": {"type": "array", "items": {"type": "string"}},
        "keep": {"type": "boolean"},
        "reason": {"type": "string"},
        "language": {"type": "string"},
    },
    "required": ["title", "topic", "summary", "details", "keep", "reason", "language"],
    "additionalProperties": False,
}
REQUIRED = ("title", "topic", "summary", "keep")

SYSTEM_PROMPT = (
    "You write short review cards for videos someone saved on TikTok, Instagram and YouTube, so they "
    "can decide what to keep without rewatching. Answer only with the structured output."
)

RULES = """Rules:
- Use only the caption (or title and description), transcript, chapter titles, frames and images given here. Never invent details.
- details: concrete items only (quantities, steps, names, addresses, prices, products, links mentioned). Use an empty list if there are none.
- Mark proper nouns that look misheard with (?), for example "Borough Market (?)".
- topic: {topic_rule}
- title: 60 characters at most. summary: 3 sentences at most. reason: 12 words at most.
- keep: true if it holds something the viewer could use later (a recipe, place, technique, product or idea worth filing); false for pure entertainment or nothing concrete.
- language: the main language spoken or written in the post, named in English.
- British English. Do not use em dashes: use "-", ":" or brackets instead."""


class CardError(Exception):
    pass


@dataclass
class CardResult:
    card: dict
    usage: dict = field(default_factory=dict)


def sanitise(text: str) -> str:
    """No em dashes in anything the reader sees; spaced en dashes become hyphens too."""
    text = re.sub(r"\s*\u2014\s*", " - ", text)
    text = re.sub(r"\s+\u2013\s+", " - ", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def is_long(row: dict) -> bool:
    return (row.get("duration") or 0) > LONG_VIDEO_S


def _clock(seconds) -> str:
    s = int(seconds or 0)
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def chapters(row: dict) -> list[str]:
    """'1:07 Series preview' lines from the stored YouTube chapters."""
    try:
        items = json.loads(row.get("chapters") or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    out = [f"{_clock(c.get('start'))} {sanitise(str(c.get('title') or ''))}"
           for c in items if isinstance(c, dict) and str(c.get("title") or "").strip()]
    return out[:MAX_CHAPTERS]


def cut_transcript(text: str) -> tuple[str, float | None]:
    """(text, share kept) with the text cut between words at MAX_TRANSCRIPT_CHARS; share None if whole."""
    text = (text or "").strip()
    if len(text) <= MAX_TRANSCRIPT_CHARS:
        return text, None
    head = text[:MAX_TRANSCRIPT_CHARS + 1]
    space = head.rfind(" ")
    head = head[:space] if space > MAX_TRANSCRIPT_CHARS * 0.9 else head[:MAX_TRANSCRIPT_CHARS]
    head = head.rstrip()
    return head, len(head) / len(text)


def transcript_for_card(row: dict) -> tuple[str, str | None]:
    """The transcript to send, and a note for the card when it covers only part of the video
    (cut here for length, or whisper stopped after WHISPER_MAX_S)."""
    text, share = cut_transcript(row.get("transcript") or "")
    duration = row.get("duration") or 0
    heard = duration
    if row.get("transcript_source") == "whisper" and duration > WHISPER_MAX_S:
        heard = WHISPER_MAX_S
    if share is None and heard == duration:
        return text, None
    share = 1.0 if share is None else share
    if duration:
        return text, (f"transcript cut: covers about the first {round(heard * share / 60)}"
                      f" of {round(duration / 60)} minutes")
    return text, f"transcript cut to its first {round(share * 100)}%"


def topic_rule(topics: list[str], preferred: str | None = None) -> str:
    if topics:
        rule = (f"pick one of these existing topics when one fits: {', '.join(topics)}. "
                "Otherwise give one short Title Case topic.")
    else:
        rule = "one short Title Case topic, such as Cooking or Travel."
    if preferred:  # `add --topic`
        return (f"{preferred}, which the viewer chose for this post, unless the post is clearly unrelated to "
                f"{preferred}. Only if it is: {rule}")
    return rule


def build_prompt(row: dict, topics: list[str], frames: list[Path]) -> str:
    youtube = row.get("platform") == "youtube"
    platform = PLATFORM_NAME.get(row.get("platform") or "", "Instagram")
    caption = (row.get("caption") or "").strip()[:MAX_CAPTION_CHARS] or "(no caption)"
    transcript, cut = transcript_for_card(row)
    transcript = transcript or "(no speech found)"
    source = {"subtitles": "from the platform's subtitles", "whisper": "machine transcription of the audio",
              "frames": "machine transcription; very little speech",
              "caption-only": "no usable speech"}.get(row.get("transcript_source") or "", "")
    if youtube:
        creator = f"Channel: {row['uploader']}" if row.get("uploader") else "Channel: unknown"
    else:
        creator = f"Creator: @{row['uploader']}" if row.get("uploader") else "Creator: unknown"
    rules = RULES.format(topic_rule=topic_rule(topics, row.get("default_topic")))
    long_video = is_long(row)
    if long_video:
        rules += (f"\n- This video is {round(row['duration'] / 60)} minutes long, so details may be up to "
                  f"{MAX_LONG_DETAILS} key points: the main ideas or takeaways in the order they come up, "
                  f"plus any concrete items. Never more than {MAX_LONG_DETAILS}.")
    parts = [
        f"Write a review card for this saved {platform} {'video' if youtube else 'post'}.",
        "",
        rules,
        "",
        f"{'Video' if youtube else 'Post'}: {row.get('url', '')}",
        creator,
        "",
        ('Title and description:\n"""\n' if youtube else 'Caption:\n"""\n') + caption + '\n"""',
    ]
    marks = chapters(row) if long_video else []
    if marks:
        parts += ["", "Chapters:", *marks]
    photo_post = row.get("transcript_source") == "images"
    if not photo_post:
        parts += [
            "",
            f"Transcript ({source}):" if source else "Transcript:",
            '"""\n' + transcript + '\n"""',
        ]
    if cut:
        parts += ["", f"Note: the transcript was cut ({cut}). Summarise what it covers and do not guess "
                  "what comes later" + (" (the chapter titles show the rest)." if marks else ".")]
    if frames:
        listing = "\n".join(f"- {f}" for f in frames)
        if photo_post:
            n = len(frames)
            parts += ["", f"This is a photo post with no speech: {n} image{'s' if n != 1 else ''}, in order. "
                      "Read every one with the Read tool (several at a time is fine) and use the text on "
                      "them and what they show:", listing]
        else:
            parts += ["", f"There is little speech, so here are {len(frames)} still frames from the video. "
                      "Read each one with the Read tool and use any on-screen text:", listing]
    return "\n".join(parts) + "\n"


def build_command(model: str, frames_dir: Path | None, claude_cmd: list[str]) -> list[str]:
    cmd = list(claude_cmd) + [
        "-p",
        "--output-format", "json",
        "--model", model,
        "--json-schema", json.dumps(SCHEMA, separators=(",", ":")),
        "--system-prompt", SYSTEM_PROMPT,
        "--setting-sources", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    ]
    if frames_dir is not None:
        cmd += ["--tools", "Read", "--allowedTools", "Read", "--add-dir", str(frames_dir)]
    else:
        cmd += ["--tools", ""]
    return cmd


def _strip_fences(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        return m.group(1)
    m = re.search(r"\{.*\}", text, re.S)
    return m.group(0) if m else text


def normalise_topic(raw: str, topics: list[str], title_case: bool = True) -> str:
    """A topic that is safe as a folder name, spelt like an existing topic when one matches.
    New topics from Claude are put in Title Case; a name the user typed (title_case=False) is kept."""
    t = re.split(r"[/\\|>]", raw.strip(), maxsplit=1)[0]
    t = re.sub(r'[<>:"?*\x00-\x1f]', " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    if not t:
        return "Unsorted"
    for existing in topics:
        if existing.lower() == t.lower():
            return existing
    if not title_case:
        return t[:40]
    return " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in t.split(" "))[:40]


def validate(data, topics: list[str]) -> dict:
    if not isinstance(data, dict):
        raise CardError("card is not a JSON object")
    missing = [k for k in REQUIRED if data.get(k) in (None, "")]
    if missing:
        raise CardError(f"card is missing {', '.join(missing)}")
    if not isinstance(data["keep"], bool):
        raise CardError("card keep is not true/false")
    details = data.get("details") or []
    if isinstance(details, str):
        details = details.splitlines()
    details = [sanitise(str(d)).lstrip("-*• ").strip() for d in details]
    title = sanitise(str(data["title"]))
    if len(title) > 60:
        title = title[:59].rstrip() + "…"
    return {
        "title": title,
        "topic": normalise_topic(str(data["topic"]), topics),
        "summary": sanitise(str(data["summary"])),
        "details": [d for d in details if d],
        "keep": data["keep"],
        "reason": sanitise(str(data.get("reason") or "")),
        "language": sanitise(str(data.get("language") or "")),
    }


def parse_output(stdout: str, topics: list[str]) -> CardResult:
    try:
        outer = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        raise CardError(f"claude output is not JSON: {stdout.strip()[:200]!r}")
    if not isinstance(outer, dict):
        raise CardError("claude output is not a JSON object")
    if outer.get("is_error"):
        raise CardError(f"claude reported an error: {str(outer.get('result'))[:200]}")
    data = outer.get("structured_output")
    if data is None:
        try:
            data = json.loads(_strip_fences(outer.get("result") or ""))
        except json.JSONDecodeError:
            raise CardError(f"no card in claude output: {str(outer.get('result'))[:200]!r}")
    return CardResult(validate(data, topics), outer.get("usage") or {})


def make_card(row: dict, topics: list[str], frames: list[Path], model: str,
              claude_cmd: list[str] | None = None, cwd: Path | None = None) -> CardResult:
    frames = [Path(f) for f in frames]
    frames_dir = frames[0].parent if frames else None
    cmd = build_command(model, frames_dir, claude_cmd or ["claude"])
    timeout = TIMEOUT_S + TIMEOUT_PER_IMAGE_S * len(frames)
    try:
        p = subprocess.run(cmd, input=build_prompt(row, topics, frames), capture_output=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           cwd=str(frames_dir or cwd or Path.cwd()))
    except subprocess.TimeoutExpired:
        raise CardError(f"claude timed out after {timeout} s")
    except FileNotFoundError:
        raise CardError("claude CLI not found on PATH")
    if p.returncode != 0 and not p.stdout.strip():
        raise CardError(f"claude exited {p.returncode}: {p.stderr.strip()[:200]}")
    preferred = row.get("default_topic")
    res = parse_output(p.stdout, topics + [preferred] if preferred and preferred not in topics else topics)
    if is_long(row):
        res.card["details"] = res.card["details"][:MAX_LONG_DETAILS]
    _, cut = transcript_for_card(row)
    if cut:
        res.card["cut"] = cut
    return res
