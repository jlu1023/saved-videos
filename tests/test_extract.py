import shutil
import subprocess

import numpy as np
import pytest

from saved_videos import extract

VTT = """WEBVTT
Kind: captions
Language: en

NOTE this is a note
spanning two lines

STYLE
::cue { color: white }

intro
00:00:00.000 --> 00:00:02.000 align:start position:0%
Today I&#39;m making<00:00:00.500><c> noodles</c>

00:00:02.000 --> 00:00:04.000
Today I'm making noodles
boil 200 grams

00:00:04.000 --> 00:00:06.000
boil 200 grams
for four minutes

00:00:06.000 --> 00:00:07.000
for four minutes
"""

SRT = """1
00:00:00,000 --> 00:00:02,000
<i>Hello</i>

2
00:00:01,000 --> 00:00:02,500
Hello there

3
00:00:02,500 --> 00:00:04,000
Hello there
{\\an8}general Kenobi &amp; friends
"""


def test_vtt_to_text():
    assert extract.subtitles_to_text(VTT) == "Today I'm making noodles boil 200 grams for four minutes"


def test_srt_to_text():
    assert extract.subtitles_to_text(SRT) == "Hello there general Kenobi & friends"


def test_crlf_and_bom():
    text = "﻿" + SRT.replace("\n", "\r\n")
    assert extract.subtitles_to_text(text) == "Hello there general Kenobi & friends"


def test_empty_subtitles():
    assert extract.subtitles_to_text("WEBVTT\n\n") == ""


def test_word_count():
    assert extract.word_count("one two  three") == 3
    assert extract.word_count("") == 0
    assert extract.word_count("你好世界") == 4
    assert extract.word_count("I love 拉面 a lot") == 6


def _fake_transcribe(text):
    calls = []

    def fn(path):
        calls.append(path)
        return text

    fn.calls = calls
    return fn


def _fake_frames(n):
    def fn(video, out_dir, duration):
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for i in range(n):
            p = out_dir / f"frame_{i + 1}.jpg"
            p.write_bytes(b"jpg")
            paths.append(p)
        return paths

    return fn


LONG = "this sentence has plenty of words in it so it clearly counts as real speech for the card"


def test_subtitles_win_over_whisper(tmp_path):
    (tmp_path / "video.mp4").write_bytes(b"x")
    (tmp_path / "subs.en.vtt").write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:00:05.000\n" + LONG + "\n", encoding="utf-8"
    )
    tr = _fake_transcribe("whisper text")
    res = extract.extract(tmp_path, duration=10, transcribe=tr, frames=_fake_frames(5))
    assert res.source == "subtitles"
    assert res.transcript == LONG
    assert res.frames == []
    assert tr.calls == []


def test_whisper_when_no_subtitles(tmp_path):
    (tmp_path / "video.mp4").write_bytes(b"x")
    res = extract.extract(tmp_path, duration=10, transcribe=_fake_transcribe(LONG), frames=_fake_frames(5))
    assert res.source == "whisper"
    assert res.transcript == LONG
    assert res.frames == []


def test_frames_when_little_speech(tmp_path):
    (tmp_path / "video.mp4").write_bytes(b"x")
    res = extract.extract(tmp_path, duration=10, transcribe=_fake_transcribe("la la la"), frames=_fake_frames(5))
    assert res.source == "frames"
    assert res.transcript == "la la la"
    assert len(res.frames) == 5


def test_caption_only_when_no_frames(tmp_path):
    (tmp_path / "video.mp4").write_bytes(b"x")
    res = extract.extract(tmp_path, duration=10, transcribe=_fake_transcribe(""), frames=_fake_frames(0))
    assert res.source == "caption-only"
    assert res.frames == []


def test_missing_video_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        extract.extract(tmp_path, duration=10, transcribe=_fake_transcribe(""), frames=_fake_frames(0))


def _photo_post(media_dir, n):
    d = media_dir / "images"
    d.mkdir(parents=True)
    for i in range(n, 0, -1):  # written out of order: they come back in slide order
        (d / f"image_{i:02d}.jpg").write_bytes(b"jpg")
    (d / "raw_99").write_bytes(b"half-downloaded")  # never handed to Claude


def test_photo_post_goes_to_claude_as_images(tmp_path):
    _photo_post(tmp_path, 12)
    tr = _fake_transcribe("never called")
    res = extract.extract(tmp_path, duration=None, transcribe=tr, frames=_fake_frames(5))
    assert res.source == "images"
    assert res.transcript == ""
    assert [f.name for f in res.frames] == [f"image_{i:02d}.jpg" for i in range(1, 13)]
    assert tr.calls == []
    assert extract.has_media(tmp_path)
    assert extract.card_images(tmp_path, "images") == res.frames
    assert extract.card_images(tmp_path, "frames") == []
    assert extract.card_images(tmp_path, "whisper") == []


needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")


@needs_ffmpeg
def test_ffmpeg_decode_and_frames(tmp_path):
    video = tmp_path / "video.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=360x640:rate=10",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-t", "3",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video)],
        check=True, capture_output=True,
    )
    audio = extract.decode_audio(video)
    assert audio.dtype == np.float32
    assert abs(len(audio) / 16000 - 3.0) < 0.2
    frames = extract.extract_frames(video, tmp_path / "frames", duration=3.0)
    assert len(frames) == 5
    assert all(f.exists() and f.stat().st_size > 0 for f in frames)


def test_audio_only_goes_to_whisper(tmp_path):
    (tmp_path / "audio.m4a").write_bytes(b"x")
    tr = _fake_transcribe(LONG)
    res = extract.extract(tmp_path, duration=900, transcribe=tr, frames=_fake_frames(5))
    assert res.source == "whisper" and res.transcript == LONG
    assert [p.name for p in tr.calls] == ["audio.m4a"]


def test_subtitles_only_need_no_media(tmp_path):
    (tmp_path / "subs.en-orig.vtt").write_text("WEBVTT\n\n00:00:00.000 --> 00:00:05.000\n" + LONG + "\n",
                                               encoding="utf-8")
    tr = _fake_transcribe("whisper text")
    res = extract.extract(tmp_path, duration=900, transcribe=tr, frames=_fake_frames(5))
    assert res.source == "subtitles" and res.transcript == LONG
    assert tr.calls == []


def test_short_with_little_speech_fetches_a_video_for_frames(tmp_path):
    (tmp_path / "audio.webm").write_bytes(b"x")
    fetched = []

    def fetch_video():
        v = tmp_path / "video.mp4"
        v.write_bytes(b"x")
        fetched.append(v)
        return v

    res = extract.extract(tmp_path, duration=40, transcribe=_fake_transcribe("la la"), frames=_fake_frames(5),
                          fetch_video=fetch_video)
    assert len(fetched) == 1
    assert res.source == "frames" and len(res.frames) == 5


def test_no_video_and_no_getter_means_caption_only(tmp_path):
    (tmp_path / "audio.m4a").write_bytes(b"x")
    res = extract.extract(tmp_path, duration=1200, transcribe=_fake_transcribe("la la"), frames=_fake_frames(5))
    assert res.source == "caption-only" and res.frames == [] and res.transcript == "la la"


def test_getter_that_finds_nothing_means_caption_only(tmp_path):
    (tmp_path / "audio.m4a").write_bytes(b"x")
    res = extract.extract(tmp_path, duration=40, transcribe=_fake_transcribe(""), frames=_fake_frames(5),
                          fetch_video=lambda: None)
    assert res.source == "caption-only"


def test_has_media(tmp_path):
    assert not extract.has_media(tmp_path)
    (tmp_path / "subs.en.vtt").write_text("WEBVTT\n", encoding="utf-8")
    assert extract.has_media(tmp_path)


@needs_ffmpeg
def test_decode_audio_cap(tmp_path):
    audio = tmp_path / "audio.m4a"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:sample_rate=44100", "-t", "3", "-c:a", "aac", str(audio)],
                   check=True, capture_output=True)
    assert abs(len(extract.decode_audio(audio, max_seconds=1)) / 16000 - 1.0) < 0.1
    assert abs(len(extract.decode_audio(audio)) / 16000 - 3.0) < 0.2
