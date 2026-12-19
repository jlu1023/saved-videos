"""Turn downloaded media into text: subtitles, else local whisper, else still frames.

TikTok and Instagram videos arrive as a small video. YouTube arrives as subtitles alone, or as
audio alone when there are none; a Short that needs frames fetches its video copy on demand
(the `fetch_video` callable from youtube.py). Photo posts (TikTok slideshows, Instagram photos
and carousels) arrive as images, which go to Claude as they are: source `images`.

faster-whisper is fed a 16 kHz mono float32 numpy array decoded by ffmpeg, never a file
path (the PyAV build on this machine rejects `metadata_errors` when given a path).
"""

from __future__ import annotations

import html
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import images as photo_images

MIN_WORDS = 15
N_FRAMES = 5
FRAME_HEIGHT = 720
WHISPER_MAX_S = 3600  # transcribe at most the first hour (the card step caps text anyway)
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".m4v")
AUDIO_EXTS = (".m4a", ".mp3", ".opus", ".ogg", ".oga", ".aac", ".wav", ".flac", ".mka", ".webm")
SUB_EXTS = (".vtt", ".srt")

_TAG = re.compile(r"<[^>]+>")
_ASS = re.compile(r"\{\\[^}]*\}")
_WORD = re.compile(r"[぀-ヿ㐀-鿿豈-﫿가-힯]|[^\s぀-ヿ㐀-鿿豈-﫿가-힯]+")


@dataclass
class ExtractResult:
    transcript: str
    source: str  # subtitles, whisper, frames, images, caption-only
    frames: list[Path] = field(default_factory=list)


def _clean_line(line: str) -> str:
    line = _ASS.sub("", _TAG.sub("", line))
    line = html.unescape(line).replace(" ", " ")
    return re.sub(r"\s+", " ", line).strip()


def subtitles_to_text(content: str) -> str:
    """VTT or SRT to plain text: no header, notes, cue ids or timestamps; rolling repeats removed."""
    content = content.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    kept: list[str] = []
    for block in re.split(r"\n\s*\n", content):
        lines = block.split("\n")
        arrow = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if arrow is None:
            continue  # WEBVTT header, NOTE, STYLE, REGION
        for raw in lines[arrow + 1:]:
            line = _clean_line(raw)
            if not line:
                continue
            if kept and line == kept[-1]:
                continue
            if kept and line.startswith(kept[-1] + " "):
                kept[-1] = line  # rolling caption that grows word by word
                continue
            if kept and kept[-1].endswith(" " + line):
                continue
            kept.append(line)
    return " ".join(kept).strip()


def word_count(text: str) -> int:
    """Whitespace words, with each CJK character counted as one."""
    return len(_WORD.findall(text or ""))


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, **kw)


def decode_audio(media: Path, max_seconds: float | None = None) -> np.ndarray:
    """Decode the audio track to 16 kHz mono float32. Empty array if there is no audio."""
    limit = ["-t", f"{max_seconds:g}"] if max_seconds else []
    p = _run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(media), *limit, "-vn", "-ac", "1",
              "-ar", "16000", "-f", "f32le", "-"])
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", errors="replace")
        if "does not contain any stream" in err or "matches no streams" in err:
            return np.zeros(0, dtype=np.float32)
        raise RuntimeError(f"ffmpeg audio decode failed: {err.strip()[-300:]}")
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


_MODEL = None


def _whisper(model_path: Path):
    global _MODEL
    if _MODEL is None:
        from faster_whisper import WhisperModel

        _MODEL = WhisperModel(str(model_path), device="cpu", compute_type="int8")
    return _MODEL


def whisper_text(audio: np.ndarray, model_path: Path) -> str:
    if audio.size < 16000 // 2:  # under half a second
        return ""
    segments, _info = _whisper(model_path).transcribe(audio, language=None, vad_filter=True, beam_size=5)
    return " ".join(s.text.strip() for s in segments if s.text.strip()).strip()


def probe_duration(video: Path) -> float | None:
    p = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
             encoding="utf-8", errors="replace")
    try:
        return float(p.stdout.strip())
    except ValueError:
        return None


def extract_frames(video: Path, out_dir: Path, duration: float | None, n: int = N_FRAMES) -> list[Path]:
    """n evenly spaced JPEG frames, at most FRAME_HEIGHT tall. Returns the ones that worked."""
    duration = duration or probe_duration(video) or 0
    if duration <= 0:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for i in range(n):
        t = duration * (i + 0.5) / n
        out = out_dir / f"frame_{i + 1}.jpg"
        p = _run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video),
                  "-frames:v", "1", "-vf", f"scale=-2:'min({FRAME_HEIGHT},ih)'", "-q:v", "3", str(out)])
        if p.returncode == 0 and out.exists() and out.stat().st_size > 0:
            frames.append(out)
    return frames


def find_video(media_dir: Path) -> Path | None:
    for f in sorted(media_dir.glob("video.*")):
        if f.suffix.lower() in VIDEO_EXTS:
            return f
    return None


def find_subtitles(media_dir: Path) -> Path | None:
    for f in sorted(media_dir.glob("subs*")):
        if f.suffix.lower() in SUB_EXTS:
            return f
    return None


def find_audio(media_dir: Path) -> Path | None:
    for f in sorted(media_dir.glob("audio.*")):
        if f.suffix.lower() in AUDIO_EXTS + VIDEO_EXTS:
            return f
    return None


def find_frames(media_dir: Path) -> list[Path]:
    return sorted((Path(media_dir) / "frames").glob("frame_*.jpg"))


def has_media(media_dir: Path) -> bool:
    """Anything the extract step can work from: a video, an audio file, subtitles or images."""
    return (any(find(media_dir) is not None for find in (find_video, find_audio, find_subtitles))
            or bool(photo_images.find(media_dir)))


def card_images(media_dir: Path, source: str | None) -> list[Path]:
    """The pictures Claude reads for a card: video frames, or a photo post's images."""
    if source == "frames":
        return find_frames(media_dir)
    if source == "images":
        return photo_images.find(media_dir)
    return []


def extract(media_dir: Path, duration: float | None, model_path: Path | None = None,
            transcribe=None, frames=None, fetch_video=None) -> ExtractResult:
    """Subtitles, else whisper; if that gives under MIN_WORDS words, add frames for Claude.
    With no video on disk, `fetch_video()` (YouTube Shorts only) may supply one for frames.
    A photo post (images and no video) has no speech: its images go to Claude as they are."""
    video, audio, subs = find_video(media_dir), find_audio(media_dir), find_subtitles(media_dir)
    if video is None and audio is None and subs is None:
        pictures = photo_images.find(media_dir)
        if pictures:
            return ExtractResult("", "images", pictures)
        raise FileNotFoundError(f"no downloaded video, audio, subtitles or images in {media_dir}")
    transcribe = transcribe or (lambda m: whisper_text(decode_audio(m, WHISPER_MAX_S), model_path))
    frames = frames or extract_frames

    text, source = "", ""
    if subs is not None:
        text = subtitles_to_text(subs.read_text(encoding="utf-8", errors="replace"))
        source = "subtitles" if text else ""
    if not text and (audio or video) is not None:
        text = transcribe(audio or video) or ""
        source = "whisper"
    if word_count(text) >= MIN_WORDS:
        return ExtractResult(text, source)
    if video is None and fetch_video is not None:
        video = fetch_video()
    shots = frames(video, media_dir / "frames", duration) if video is not None else []
    return ExtractResult(text, "frames" if shots else "caption-only", list(shots))
