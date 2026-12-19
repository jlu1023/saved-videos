import pytest

from saved_videos import ids, store


@pytest.fixture
def conn(tmp_path):
    c = store.connect(tmp_path / "state.db")
    yield c
    c.close()


def ref(url):
    return ids.normalise(url)


def test_add_and_first_batch_wins(conn):
    r = ref("https://www.tiktok.com/@a/video/111")
    assert store.add(conn, r, batch="one", source="chrome", saved_at="2026-03-04T10:00:00Z") is True
    assert store.add(conn, r, batch="two", source="manual") is False
    row = store.get(conn, "tiktok:111")
    assert row["batch"] == "one"
    assert row["source"] == "chrome"
    assert row["status"] == "queued"
    assert row["platform"] == "tiktok"
    assert row["url"] == "https://www.tiktok.com/@a/video/111"
    assert row["added_at"] and row["updated_at"]


def test_valid_transitions(conn):
    store.add(conn, ref("https://www.tiktok.com/@a/video/1"), batch="b")
    store.transition(conn, "tiktok:1", "fetched", caption="hi", uploader="a", duration=12.5)
    store.transition(conn, "tiktok:1", "extracted", transcript="words", transcript_source="whisper")
    store.transition(conn, "tiktok:1", "carded", card_json="{}", keep=1, topic="Cooking")
    store.transition(conn, "tiktok:1", "filed")
    row = store.get(conn, "tiktok:1")
    assert row["status"] == "filed"
    assert row["caption"] == "hi"
    assert row["duration"] == 12.5
    assert row["transcript_source"] == "whisper"
    assert row["topic"] == "Cooking"


def test_invalid_transition_raises(conn):
    store.add(conn, ref("https://www.tiktok.com/@a/video/1"), batch="b")
    with pytest.raises(ValueError):
        store.transition(conn, "tiktok:1", "carded")
    with pytest.raises(ValueError):
        store.transition(conn, "tiktok:1", "bogus")


def test_same_state_is_idempotent(conn):
    store.add(conn, ref("https://www.tiktok.com/@a/video/1"), batch="b")
    store.transition(conn, "tiktok:1", "fetched", caption="x")
    store.transition(conn, "tiktok:1", "fetched", caption="y")
    assert store.get(conn, "tiktok:1")["caption"] == "y"


def test_fail_and_retry(conn):
    store.add(conn, ref("https://www.tiktok.com/@a/video/1"), batch="b")
    store.add(conn, ref("https://www.tiktok.com/@a/video/2"), batch="b")
    store.add(conn, ref("https://www.tiktok.com/@a/video/3"), batch="other")
    store.transition(conn, "tiktok:1", "failed", error="removed: Video unavailable")
    store.transition(conn, "tiktok:3", "failed", error="private")
    assert store.retry(conn, "b") == 1
    row = store.get(conn, "tiktok:1")
    assert row["status"] == "queued"
    assert row["error"] is None
    assert store.get(conn, "tiktok:3")["status"] == "failed"


def test_pending_filters_and_order(conn):
    for i, url in enumerate([
        "https://www.tiktok.com/@a/video/1",
        "https://www.instagram.com/p/AAA/",
        "https://www.tiktok.com/@a/video/2",
    ]):
        store.add(conn, ref(url), batch="b")
    store.transition(conn, "tiktok:2", "fetched")
    keys = [r["key"] for r in store.pending(conn)]
    assert keys == ["tiktok:1", "instagram:AAA", "tiktok:2"]
    assert [r["key"] for r in store.pending(conn, platform="instagram")] == ["instagram:AAA"]
    assert [r["key"] for r in store.pending(conn, batch="nope")] == []
    store.transition(conn, "tiktok:1", "failed", error="x")
    assert [r["key"] for r in store.pending(conn)] == ["instagram:AAA", "tiktok:2"]


def test_counts(conn):
    store.add(conn, ref("https://www.tiktok.com/@a/video/1"), batch="b")
    store.add(conn, ref("https://www.tiktok.com/@a/video/2"), batch="b")
    store.transition(conn, "tiktok:2", "failed", error="x")
    assert store.counts(conn) == {"b": {"queued": 1, "failed": 1}}


def test_rekey_short_link(conn):
    short = ref("https://vm.tiktok.com/ZMabc/")
    store.add(conn, short, batch="b")
    assert store.rekey(conn, short.key, "tiktok:999", "https://www.tiktok.com/@u/video/999") == "tiktok:999"
    assert store.get(conn, short.key) is None
    assert store.get(conn, "tiktok:999")["url"] == "https://www.tiktok.com/@u/video/999"


def test_rekey_duplicate_drops_short_row(conn):
    store.add(conn, ref("https://www.tiktok.com/@u/video/999"), batch="first")
    short = ref("https://vm.tiktok.com/ZMabc/")
    store.add(conn, short, batch="second")
    assert store.rekey(conn, short.key, "tiktok:999", "https://www.tiktok.com/@u/video/999") is None
    assert store.get(conn, short.key) is None
    assert store.get(conn, "tiktok:999")["batch"] == "first"


def test_old_database_gains_the_chapters_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(str(path))
    old.executescript(store.SCHEMA.replace("    chapters TEXT,\n", ""))
    old.execute("INSERT INTO videos (key, seq, platform, url, batch, status, added_at, updated_at)"
                " VALUES ('tiktok:1', 1, 'tiktok', 'u', 'b', 'carded', 't', 't')")
    old.commit()
    assert "chapters" not in {r[1] for r in old.execute("PRAGMA table_info(videos)")}
    old.close()
    c = store.connect(path)
    try:
        assert store.get(c, "tiktok:1")["chapters"] is None
        store.update(c, "tiktok:1", chapters='[{"start": 0, "title": "Intro"}]')
        assert store.get(c, "tiktok:1")["chapters"].startswith("[")
    finally:
        c.close()
    store.connect(path).close()  # a second connect does not try to add it again


def test_default_topic_is_stored_and_the_first_batch_keeps_its_own(conn):
    r = ref("https://www.tiktok.com/@a/video/111")
    assert store.add(conn, r, batch="one", default_topic="Philosophy")
    assert not store.add(conn, r, batch="two", default_topic="Cooking")
    store.add(conn, ref("https://www.tiktok.com/@a/video/222"), batch="one")
    assert store.get(conn, "tiktok:111")["default_topic"] == "Philosophy"
    assert store.get(conn, "tiktok:222")["default_topic"] is None


def test_old_database_gains_the_default_topic_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(str(path))
    old.executescript(store.SCHEMA.replace("    default_topic TEXT,\n", "").replace("    chapters TEXT,\n", ""))
    old.execute("INSERT INTO videos (key, seq, platform, url, batch, status, added_at, updated_at)"
                " VALUES ('tiktok:1', 1, 'tiktok', 'u', 'b', 'queued', 't', 't')")
    old.commit()
    old.close()
    c = store.connect(path)
    try:
        assert store.get(c, "tiktok:1")["default_topic"] is None
        assert store.add(c, ref("https://www.tiktok.com/@a/video/2"), batch="b", default_topic="Philosophy")
        assert store.get(c, "tiktok:2")["default_topic"] == "Philosophy"
    finally:
        c.close()
