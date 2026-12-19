import json

import pytest

from saved_videos import config, ids, render, store


def card_json(title, topic, keep=True, details=("200 g wheat noodles",), reason="clear recipe with quantities"):
    return json.dumps({"title": title, "topic": topic, "summary": "Summary sentences.", "details": list(details),
                       "keep": keep, "reason": reason, "language": "English"})


@pytest.fixture
def env(tmp_path):
    cfg = config.load(output_dir=tmp_path / "out", data=tmp_path / "data")
    conn = store.connect(cfg.db_path)
    rows = [
        ("https://www.tiktok.com/@chef.anna/video/7312345678901234567", "Crispy chilli oil noodles", "Cooking", True),
        ("https://www.tiktok.com/@fighter/video/7312345678901234568", "Teep defence drill", "Muay Thai", True),
        ("https://www.instagram.com/reel/CRaaa111/", "Funny cat", "Pets", False),
    ]
    for url, title, topic, keep in rows:
        ref = ids.normalise(url)
        store.add(conn, ref, batch="b1", source="chrome", saved_at="2026-03-04T10:00:00Z")
        store.transition(conn, ref.key, "fetched", uploader=url.split("@")[1].split("/")[0] if "@" in url else "cats.daily")
        store.transition(conn, ref.key, "extracted", transcript="t", transcript_source="subtitles")
        store.transition(conn, ref.key, "carded", card_json=card_json(title, topic, keep), keep=int(keep), topic=topic)
    bad = ids.normalise("https://www.tiktok.com/@x/video/999")
    store.add(conn, bad, batch="b1")
    store.transition(conn, bad.key, "failed", error="removed: Video not available")
    store.add(conn, ids.normalise("https://www.tiktok.com/@x/video/1000"), batch="b1")
    yield cfg, conn
    conn.close()


def test_card_block_format(env):
    cfg, conn = env
    text = render.render_batch("b1", store.rows(conn, "b1"))
    expected = (
        "### Crispy chilli oil noodles\n"
        "- [x] keep <!-- sv:tiktok:7312345678901234567 -->\n"
        "topic:: Cooking\n"
        "[@chef.anna on TikTok](https://www.tiktok.com/@chef.anna/video/7312345678901234567)"
        " · saved 4 Mar 2026 · from subtitles\n"
        "Summary sentences.\n"
        "- 200 g wheat noodles\n"
        "Claude: keep (clear recipe with quantities)\n"
    )
    assert expected in text
    assert "- [ ] keep <!-- sv:instagram:CRaaa111 -->" in text
    assert "Claude: drop (clear recipe with quantities)" in text
    assert "[@cats.daily on Instagram](https://www.instagram.com/reel/CRaaa111/)" in text


def test_sections_and_header(env):
    cfg, conn = env
    text = render.render_batch("b1", store.rows(conn, "b1"))
    heads = [line for line in text.splitlines() if line.startswith("## ")]
    assert heads == ["## Cooking", "## Muay Thai", "## Pets", "## Couldn't fetch"]
    assert "[tiktok:999](https://www.tiktok.com/@x/video/999): removed: Video not available" in text
    assert "tick = file" in text.lower() or "ticked" in text.lower()
    assert "1 still to process" in text
    assert "\u2014" not in text


def test_round_trip_preserves_edits(env):
    cfg, conn = env
    path = render.write_batch_note(conn, cfg, "b1")
    assert path == cfg.output_dir / "inbox" / "b1.md"
    text = path.read_text(encoding="utf-8")
    # The reviewer unticks the noodles, ticks the cat and moves it to Art, retitles nothing else.
    text = text.replace("- [x] keep <!-- sv:tiktok:7312345678901234567 -->",
                        "- [ ] keep <!-- sv:tiktok:7312345678901234567 -->")
    text = text.replace("- [ ] keep <!-- sv:instagram:CRaaa111 -->\ntopic:: Pets",
                        "- [x] keep <!-- sv:instagram:CRaaa111 -->\ntopic:: art")
    path.write_text(text, encoding="utf-8")

    # A new card arrives and the note is re-rendered.
    new = ids.normalise("https://www.tiktok.com/@x/video/1000")
    store.transition(conn, new.key, "fetched")
    store.transition(conn, new.key, "extracted", transcript="t", transcript_source="whisper")
    store.transition(conn, new.key, "carded", card_json=card_json("Lisbon bakery", "Travel"), keep=1, topic="Travel")
    render.write_batch_note(conn, cfg, "b1", topics=["Art", "Cooking", "Travel"])

    again = path.read_text(encoding="utf-8")
    assert "- [ ] keep <!-- sv:tiktok:7312345678901234567 -->" in again
    assert "- [x] keep <!-- sv:instagram:CRaaa111 -->\ntopic:: Art" in again
    assert "## Art" in again and "## Pets" not in again
    assert "### Lisbon bakery" in again
    assert "0 still to process" not in again
    assert store.get(conn, "tiktok:7312345678901234567")["keep"] == 0
    assert store.get(conn, "instagram:CRaaa111")["topic"] == "Art"


def test_rerender_keeps_a_typed_topic_spelling(env):
    # A topic from `add --topic iOS tips` survives re-renders untouched (no "IOS Tips").
    cfg, conn = env
    store.update(conn, "instagram:CRaaa111", topic="iOS tips")
    render.write_batch_note(conn, cfg, "b1")
    render.write_batch_note(conn, cfg, "b1")
    assert store.get(conn, "instagram:CRaaa111")["topic"] == "iOS tips"
    assert "topic:: iOS tips" in cfg.batch_note("b1").read_text(encoding="utf-8")


def test_parse_note_tolerates_noise():
    text = (
        "# heading\n"
        "### A\n- [X] keep <!-- sv:tiktok:1 -->\ntopic::  Cooking  \nstuff\n"
        "### B\n- [ ] keep <!-- sv:instagram:Ab_-9 -->\nno topic line here\n"
        "### C\n- [-] keep <!-- sv:tiktok:3 -->\ntopic::\n"
    )
    parsed = render.parse_note(text)
    assert parsed == {
        "tiktok:1": {"keep": True, "topic": "Cooking"},
        "instagram:Ab_-9": {"keep": False, "topic": None},
        "tiktok:3": {"keep": False, "topic": None},
    }


def test_british_date():
    assert render.british_date("2026-03-04T10:00:00Z") == "4 Mar 2026"
    assert render.british_date(None) is None


def youtube_row(uploader="3Blue1Brown", cut=None):
    c = json.loads(card_json("Neural networks, visually", "Maths"))
    if cut:
        c["cut"] = cut
    return {"key": "youtube:aircAruvnKk", "platform": "youtube", "url": "https://www.youtube.com/watch?v=aircAruvnKk",
            "uploader": uploader, "saved_at": "2026-12-01T10:00:00Z", "transcript_source": "subtitles",
            "card_json": json.dumps(c), "keep": 1, "topic": "Maths", "status": "carded"}


def test_youtube_card_shows_channel_name_on_youtube():
    text = render.render_card(youtube_row())
    assert "[3Blue1Brown on YouTube](https://www.youtube.com/watch?v=aircAruvnKk) · saved 1 Dec 2026 · from subtitles" in text
    assert "@3Blue1Brown" not in text


def test_youtube_channel_name_cannot_break_the_link_or_add_an_em_dash():
    line = render.source_line(youtube_row(uploader="Kurz [DE] \u2014 Wissen"))
    assert line.startswith("[Kurz (DE) - Wissen on YouTube](https://www.youtube.com/watch?v=aircAruvnKk)")
    assert "\u2014" not in line


def test_cut_transcript_is_shown_on_the_card():
    text = render.render_card(youtube_row(cut="transcript cut: covers about the first 60 of 95 minutes"))
    assert "· from subtitles · transcript cut: covers about the first 60 of 95 minutes\n" in text


def test_youtube_without_channel():
    assert render.source_line(youtube_row(uploader=None)).startswith(
        "[YouTube video](https://www.youtube.com/watch?v=aircAruvnKk)")


def test_photo_post_card_says_from_images():
    row = youtube_row()
    row.update(platform="tiktok", uploader="chef.anna", transcript_source="images",
               url="https://www.tiktok.com/@chef.anna/photo/7312345678901234567")
    assert render.source_line(row) == ("[@chef.anna on TikTok](https://www.tiktok.com/@chef.anna/photo/7312345678901234567)"
                                       " · saved 1 Dec 2026 · from images")
