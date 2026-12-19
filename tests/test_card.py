import json
import sys
from pathlib import Path

import pytest

from saved_videos import card

FAKE = [sys.executable, str(Path(__file__).parent / "fake_claude.py")]
TOPICS = ["Cooking", "MMA", "Travel"]

ROW = {
    "key": "tiktok:7312345678901234567",
    "platform": "tiktok",
    "url": "https://www.tiktok.com/@chef.anna/video/7312345678901234567",
    "uploader": "chef.anna",
    "caption": "Chilli oil noodles #recipe",
    "transcript": "Boil 200 grams of wheat noodles for four minutes.",
    "transcript_source": "whisper",
}


@pytest.fixture
def run(tmp_path, monkeypatch):
    log = tmp_path / "call.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))

    def go(mode, frames=None, row=ROW):
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
        res = card.make_card(row, TOPICS, frames=frames or [], model="sonnet", claude_cmd=FAKE, cwd=tmp_path)
        return res, json.loads(log.read_text(encoding="utf-8"))

    go.log = log
    return go


def test_valid_structured_output(run):
    res, call = run("valid")
    c = res.card
    assert c["title"] == "Crispy chilli oil noodles"
    assert c["topic"] == "Cooking"  # matched to the existing folder's casing
    assert "\u2014" not in c["summary"]
    assert c["summary"] == "A quick noodle recipe - ready in ten minutes."
    assert c["details"] == ["200 g wheat noodles", "60 ml oil"]
    assert c["keep"] is True
    assert c["language"] == "English"
    assert res.usage["cache_creation_input_tokens"] == 900


def test_prompt_and_flags_without_frames(run):
    _, call = run("valid")
    argv = call["argv"]
    assert argv[:1] == ["-p"]
    for flag in ("--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"):
        assert flag in argv
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--output-format") + 1] == "json"
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert set(schema["required"]) >= {"title", "topic", "summary", "details", "keep", "reason", "language"}
    assert "--system-prompt" in argv
    assert "--bare" not in argv
    assert "--add-dir" not in argv
    p = call["prompt"]
    assert "Chilli oil noodles #recipe" in p
    assert "Boil 200 grams" in p
    assert "never invent" in p.lower()
    assert "(?)" in p
    assert "Cooking, MMA, Travel" in p
    assert "\u2014" not in p


def test_frames_allow_only_read_in_that_folder(run, tmp_path):
    fdir = tmp_path / "frames"
    fdir.mkdir()
    frames = []
    for i in range(1, 4):
        f = fdir / f"frame_{i}.jpg"
        f.write_bytes(b"jpg")
        frames.append(f)
    _, call = run("valid", frames=frames)
    argv = call["argv"]
    assert argv[argv.index("--tools") + 1] == "Read"
    assert argv[argv.index("--allowedTools") + 1] == "Read"
    assert Path(argv[argv.index("--add-dir") + 1]) == fdir
    assert all(str(f) in call["prompt"] for f in frames)


def test_photo_post_prompt_lists_every_image_and_has_no_transcript(run, tmp_path):
    idir = tmp_path / "images"
    idir.mkdir()
    pics = []
    for i in range(1, 13):
        f = idir / f"image_{i:02d}.jpg"
        f.write_bytes(b"jpg")
        pics.append(f)
    row = dict(ROW, transcript="", transcript_source="images", caption="Five noodle bowls",
               url="https://www.tiktok.com/@chef.anna/photo/7312345678901234567")
    _, call = run("valid", frames=pics, row=row)
    argv, p = call["argv"], call["prompt"]
    assert argv[argv.index("--tools") + 1] == "Read"
    assert Path(argv[argv.index("--add-dir") + 1]) == idir
    assert "photo post with no speech: 12 images" in p
    assert all(str(f) in p for f in pics)  # every slide, in one call
    assert "Transcript" not in p and "still frames" not in p
    assert "Five noodle bowls" in p


def test_fenced_result_text_is_parsed(run):
    res, _ = run("fenced")
    assert res.card["title"] == "Crispy chilli oil noodles"


def test_missing_optional_fields_get_defaults(run):
    res, _ = run("missing_optional")
    assert res.card["details"] == []
    assert res.card["reason"] == ""
    assert res.card["language"] == ""


def test_missing_required_field_fails(run):
    with pytest.raises(card.CardError, match="title"):
        run("missing_required")


def test_limits_and_new_topic(run):
    res, _ = run("long")
    assert len(res.card["title"]) <= 60
    assert res.card["topic"] == "Street Food"
    assert res.card["details"] == ["one", "two"]


@pytest.mark.parametrize("mode", ["truncated", "garbage", "error"])
def test_invalid_output_fails(run, mode):
    with pytest.raises(card.CardError):
        run(mode)


def test_sanitise():
    assert card.sanitise("a \u2014 b\u2014c") == "a - b - c"
    assert card.sanitise("x \u2013 y") == "x - y"
    assert card.sanitise("2\u20133 days") == "2\u20133 days"


# ---------- YouTube ----------

YT_ROW = {
    "key": "youtube:aircAruvnKk",
    "platform": "youtube",
    "url": "https://www.youtube.com/watch?v=aircAruvnKk",
    "uploader": "3Blue1Brown",
    "caption": "But what is a neural network?\n\nSubscribe for more.",
    "transcript": "This is a three. It's sloppily written and rendered at an extremely low resolution.",
    "transcript_source": "subtitles",
    "duration": 1120,
    "chapters": json.dumps([{"start": 0, "title": "Introduction example"}, {"start": 67, "title": "Series preview"},
                            {"start": 3725, "title": "Much later"}]),
}


def test_long_youtube_prompt_has_chapters_and_ten_points(run):
    _, call = run("valid", row=YT_ROW)
    p = call["prompt"]
    assert "saved YouTube video" in p
    assert "Channel: 3Blue1Brown" in p and "@3Blue1Brown" not in p
    assert 'Title and description:\n"""\nBut what is a neural network?' in p
    assert "0:00 Introduction example" in p and "1:07 Series preview" in p and "1:02:05 Much later" in p
    assert "19 minutes" in p
    assert "up to 10 key points" in p
    assert "\u2014" not in p


def test_short_youtube_prompt_has_no_chapters(run):
    _, call = run("valid", row=dict(YT_ROW, duration=540))
    p = call["prompt"]
    assert "Introduction example" not in p
    assert "10 key points" not in p


def test_tiktok_prompt_is_unchanged_in_shape(run):
    _, call = run("valid")
    p = call["prompt"]
    assert "saved TikTok post" in p and "Creator: @chef.anna" in p and 'Caption:\n"""' in p
    assert "10 key points" not in p


def test_long_card_keeps_at_most_ten_details(run, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_DETAILS", "14")
    res, _ = run("valid", row=YT_ROW)
    assert len(res.card["details"]) == 10


def test_very_long_transcript_is_cut_and_the_card_says_so(run):
    words = [f"w{i}" for i in range(20000)]  # about 128,000 characters
    row = dict(YT_ROW, duration=5700, transcript=" ".join(words))
    res, call = run("valid", row=row)
    p = call["prompt"]
    kept = p.split('Transcript (from the platform\'s subtitles):\n"""\n', 1)[1].split('\n"""', 1)[0]
    assert len(kept) <= card.MAX_TRANSCRIPT_CHARS
    assert kept.endswith(words[len(kept.split()) - 1])  # cut between words
    assert "was cut" in p
    note = res.card["cut"]
    assert note.startswith("transcript cut: covers about the first ")
    assert note.endswith(" of 95 minutes")
    assert 30 <= int(note.split("first ")[1].split(" ")[0]) <= 45


def test_whisper_stops_after_an_hour_and_the_card_says_so(run):
    row = dict(YT_ROW, duration=7200, transcript_source="whisper", transcript="short text " * 100)
    res, call = run("valid", row=row)
    assert res.card["cut"] == "transcript cut: covers about the first 60 of 120 minutes"
    assert "was cut" in call["prompt"]


def test_normal_transcript_is_not_marked_cut(run):
    res, call = run("valid", row=YT_ROW)
    assert "cut" not in res.card
    assert "was cut" not in call["prompt"]


def test_default_topic_is_the_preferred_topic(run, monkeypatch):
    # add --topic: Claude is told to file under it unless the post is clearly unrelated, and its
    # answer is spelt the way the user typed the topic.
    monkeypatch.setenv("FAKE_CLAUDE_TOPIC", "IOS TIPS")
    res, call = run("valid", row=dict(ROW, default_topic="iOS tips"))
    p = call["prompt"]
    assert "topic: iOS tips, which the viewer chose for this post, unless the post is clearly unrelated" in p
    assert "Only if it is: pick one of these existing topics when one fits: Cooking, MMA, Travel." in p
    assert res.card["topic"] == "iOS tips"


def test_without_a_default_topic_the_rule_is_unchanged(run):
    _, call = run("valid")
    assert "which the viewer chose" not in call["prompt"]
    assert "topic: pick one of these existing topics when one fits: Cooking, MMA, Travel." in call["prompt"]


def test_claude_can_still_choose_another_topic(run):
    res, _ = run("valid", row=dict(ROW, default_topic="Philosophy"))
    assert res.card["topic"] == "Cooking"  # clearly unrelated: Claude's own choice stands


def test_normalise_topic_keeps_a_typed_name():
    assert card.normalise_topic("  iOS   tips ", [], title_case=False) == "iOS tips"
    assert card.normalise_topic("philosophy", ["Philosophy"], title_case=False) == "Philosophy"
    assert card.normalise_topic("Ethics/Meta", [], title_case=False) == "Ethics"
    assert card.normalise_topic("ios tips", []) == "Ios Tips"
