import json

import pytest

from saved_videos import config, filing, ids, render, store


def add_card(conn, url, title, topic, keep, batch="b1"):
    ref = ids.normalise(url)
    store.add(conn, ref, batch=batch, saved_at="2026-03-04T10:00:00Z")
    store.transition(conn, ref.key, "fetched", uploader="someone")
    store.transition(conn, ref.key, "extracted", transcript="t", transcript_source="whisper")
    card = {"title": title, "topic": topic, "summary": "Short summary.", "details": ["one detail"],
            "keep": keep, "reason": "why", "language": "English"}
    store.transition(conn, ref.key, "carded", card_json=json.dumps(card), keep=int(keep), topic=topic)
    return ref.key


@pytest.fixture
def env(tmp_path):
    cfg = config.load(output_dir=tmp_path / "out", data=tmp_path / "data")
    (cfg.topics_root / "Cooking").mkdir(parents=True)
    existing = cfg.topic_note("Cooking")
    existing.write_text("---\ntype: saved-videos\n---\n# Cooking: saved videos\n\nOlder stuff.\n", encoding="utf-8")
    conn = store.connect(cfg.db_path)
    keys = {
        "noodles": add_card(conn, "https://www.tiktok.com/@a/video/1", "Chilli oil noodles", "Cooking", True),
        "teep": add_card(conn, "https://www.tiktok.com/@a/video/2", "Teep drill", "Muay Thai", True),
        "cat": add_card(conn, "https://www.instagram.com/reel/CAT/", "Funny cat", "Pets", False),
    }
    render.write_batch_note(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    yield cfg, conn, keys
    conn.close()


def test_file_batch(env):
    cfg, conn, keys = env
    report = filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    assert report.filed == {"Cooking": 1, "Muay Thai": 1}
    assert report.dropped == 1
    cooking = cfg.topic_note("Cooking").read_text(encoding="utf-8")
    assert cooking.startswith("---\ntype: saved-videos\n---\n# Cooking: saved videos\n\nOlder stuff.\n")
    assert "### Chilli oil noodles\n<!-- sv:tiktok:1 -->\n[@someone on TikTok]" in cooking
    assert "- one detail" in cooking
    new_note = cfg.topic_note("Muay Thai").read_text(encoding="utf-8")
    assert new_note.startswith("---\ntype: saved-videos\n")
    assert "<!-- sv:tiktok:2 -->" in new_note
    assert not cfg.topic_note("Pets").exists()
    assert store.get(conn, keys["noodles"])["status"] == "filed"
    assert store.get(conn, keys["cat"])["status"] == "dropped"
    assert not cfg.batch_note("b1").exists()
    assert report.archived == cfg.archive_note("b1")
    assert cfg.archive_note("b1").exists()
    assert "\u2014" not in cooking + new_note


def test_respects_reviewer_edits(env):
    cfg, conn, keys = env
    note = cfg.batch_note("b1")
    text = note.read_text(encoding="utf-8")
    text = text.replace("- [ ] keep <!-- sv:instagram:CAT -->\ntopic:: Pets",
                        "- [x] keep <!-- sv:instagram:CAT -->\ntopic:: Art")
    text = text.replace("- [x] keep <!-- sv:tiktok:2 -->", "- [ ] keep <!-- sv:tiktok:2 -->")
    note.write_text(text, encoding="utf-8")
    report = filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    assert report.filed == {"Art": 1, "Cooking": 1}
    assert report.dropped == 1
    assert "<!-- sv:instagram:CAT -->" in cfg.topic_note("Art").read_text(encoding="utf-8")
    assert not cfg.topic_note("Muay Thai").exists()


def test_filing_is_idempotent(env):
    cfg, conn, keys = env
    filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    first = cfg.topic_note("Cooking").read_text(encoding="utf-8")
    again = filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    assert again.filed == {} and again.dropped == 0
    assert cfg.topic_note("Cooking").read_text(encoding="utf-8") == first


def test_marker_already_in_topic_note_is_not_duplicated(env):
    cfg, conn, keys = env
    note = cfg.topic_note("Cooking")
    note.write_text(note.read_text(encoding="utf-8") + "\n### Chilli oil noodles\n<!-- sv:tiktok:1 -->\n",
                    encoding="utf-8")
    report = filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    assert report.already_there == 1
    assert note.read_text(encoding="utf-8").count("<!-- sv:tiktok:1 -->") == 1
    assert store.get(conn, keys["noodles"])["status"] == "filed"


def test_filing_twice_does_not_overwrite_the_old_note(env):
    cfg, conn, keys = env
    filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    add_card(conn, "https://www.tiktok.com/@a/video/3", "Dumplings", "Cooking", True)
    render.write_batch_note(conn, cfg, "b1", topics=["Cooking"])
    report = filing.file_batch(conn, cfg, "b1", topics=["Cooking"])
    assert report.archived.name == "b1 (2).md"
    assert cfg.archive_note("b1").exists()


def test_pending_items_are_reported(env):
    cfg, conn, keys = env
    store.add(conn, ids.normalise("https://www.tiktok.com/@a/video/77"), batch="b1")
    report = filing.file_batch(conn, cfg, "b1", topics=["Cooking", "Muay Thai"])
    assert report.pending == 1
    assert store.get(conn, "tiktok:77")["status"] == "queued"
