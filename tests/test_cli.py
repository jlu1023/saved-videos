import json
from pathlib import Path

import pytest

from saved_videos import card, cli, config, extract, fetch, ids, store

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def env(tmp_path):
    cfg = config.load(output_dir=tmp_path / "out", data=tmp_path / "data")
    conn = store.connect(cfg.db_path)
    yield cfg, conn
    conn.close()


def fake_fetcher(fail=None, calls=None):
    """fail maps a URL substring to a FetchError kind."""
    def fn(url, out_dir, platform, cookies=None):
        if calls is not None:
            calls.append(url)
        for frag, kind in (fail or {}).items():
            if frag in url:
                raise fetch.FetchError(kind, f"ERROR: {kind}", platform)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "video.mp4").write_bytes(b"x")
        vid = "7999999999999999999" if "vm.tiktok" in url else url.rstrip("/").rsplit("/", 1)[-1]
        real = f"https://www.tiktok.com/@u/video/{vid}" if platform == "tiktok" else url
        return fetch.Fetched(vid, real, "caption", "u", 30.0, out_dir / "video.mp4", None)
    return fn


def fake_extractor(media_dir, duration, model_path=None):
    return extract.ExtractResult("plenty of words " * 10, "whisper")


def fake_carder(fail_keys=()):
    def fn(row, topics, frames, model, claude_cmd=None, cwd=None):
        if row["key"] in fail_keys:
            raise card.CardError("claude output is not JSON")
        return card.CardResult({"title": f"Card {row['key']}", "topic": "Cooking", "summary": "S.",
                                "details": [], "keep": True, "reason": "r", "language": "English"},
                               {"input_tokens": 2, "cache_creation_input_tokens": 1000})
    return fn


def run(conn, cfg, out, **kw):
    kw.setdefault("fetcher", fake_fetcher())
    kw.setdefault("extractor", fake_extractor)
    kw.setdefault("carder", fake_carder())
    return cli.run_queue(conn, cfg, echo=out.append, sleep=lambda s: None, **kw)


def add(conn, *urls, batch="b"):
    for u in urls:
        store.add(conn, ids.normalise(u), batch=batch)


def test_run_cards_everything_and_cleans_media(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@a/video/1", "https://www.tiktok.com/@a/video/2")
    out = []
    totals = run(conn, cfg, out)
    assert totals["carded"] == 2
    assert {r["status"] for r in store.rows(conn, "b")} == {"carded"}
    assert not any(cfg.media_dir.glob("*/video.mp4"))
    note = cfg.batch_note("b").read_text(encoding="utf-8")
    assert "### Card tiktok:1" in note and "### Card tiktok:2" in note


def test_instagram_login_wall_stops_instagram_only(env):
    cfg, conn = env
    add(conn, "https://www.instagram.com/p/AAA/", "https://www.tiktok.com/@a/video/1",
        "https://www.instagram.com/p/BBB/")
    calls, out = [], []
    run(conn, cfg, out, fetcher=fake_fetcher({"/p/AAA": "login required"}, calls))
    assert store.get(conn, "instagram:AAA")["status"] == "queued"
    assert store.get(conn, "instagram:BBB")["status"] == "queued"
    assert store.get(conn, "tiktok:1")["status"] == "carded"
    assert not any("BBB" in c for c in calls)  # no hammering after the wall
    assert any("Stopping the instagram run" in line for line in out)


def test_removed_video_fails_and_run_continues(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@a/video/1", "https://www.tiktok.com/@a/video/2")
    out = []
    run(conn, cfg, out, fetcher=fake_fetcher({"/video/1": "removed"}))
    row = store.get(conn, "tiktok:1")
    assert row["status"] == "failed" and row["error"].startswith("removed")
    assert store.get(conn, "tiktok:2")["status"] == "carded"
    assert "## Couldn't fetch" in cfg.batch_note("b").read_text(encoding="utf-8")


def test_card_failure_marks_failed_and_retry_requeues(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@a/video/1")
    out = []
    run(conn, cfg, out, carder=fake_carder({"tiktok:1"}))
    row = store.get(conn, "tiktok:1")
    assert row["status"] == "failed" and row["error"].startswith("card:")
    assert not (cli.media_dir(cfg, "tiktok:1")).exists()
    assert store.retry(conn, "b") == 1
    run(conn, cfg, out)
    assert store.get(conn, "tiktok:1")["status"] == "carded"


def test_three_card_failures_in_a_row_stop_the_run(env):
    # A usage limit or login problem makes every claude call fail: stop instead of
    # downloading (and discarding) the whole queue.
    cfg, conn = env
    urls = [f"https://www.tiktok.com/@a/video/{i}" for i in range(1, 6)]
    add(conn, *urls)
    calls, out = [], []
    totals = run(conn, cfg, out, fetcher=fake_fetcher(calls=calls),
                 carder=fake_carder({f"tiktok:{i}" for i in range(1, 6)}))
    assert len(calls) == 3
    assert [store.get(conn, f"tiktok:{i}")["status"] for i in range(1, 6)] == \
        ["failed", "failed", "failed", "queued", "queued"]
    assert totals["skipped"] == 2
    assert any("3 card failures in a row" in line for line in out)


def test_a_good_card_resets_the_failure_streak(env):
    cfg, conn = env
    add(conn, *[f"https://www.tiktok.com/@a/video/{i}" for i in range(1, 6)])
    out = []
    totals = run(conn, cfg, out, carder=fake_carder({"tiktok:1", "tiktok:2", "tiktok:4", "tiktok:5"}))
    assert totals["carded"] == 1 and totals["failed"] == 4
    assert not any("in a row" in line for line in out)


def test_short_link_is_rekeyed(env):
    cfg, conn = env
    add(conn, "https://vm.tiktok.com/ZMabc/")
    out = []
    run(conn, cfg, out)
    assert store.get(conn, "tiktok:short:ZMabc") is None
    row = store.get(conn, "tiktok:7999999999999999999")
    assert row["status"] == "carded"
    assert row["url"] == "https://www.tiktok.com/@u/video/7999999999999999999"


def test_pacing_between_fetches(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@a/video/1", "https://www.tiktok.com/@a/video/2",
        "https://www.tiktok.com/@a/video/3")
    slept = []
    cli.run_queue(conn, cfg, echo=lambda s: None, sleep=slept.append, fetcher=fake_fetcher(),
                  extractor=fake_extractor, carder=fake_carder())
    assert len(slept) == 2 and all(3 <= s <= 6 for s in slept)


def test_limit_and_platform_filter(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@a/video/1", "https://www.tiktok.com/@a/video/2",
        "https://www.instagram.com/p/AAA/")
    out = []
    run(conn, cfg, out, platform="tiktok", limit=1)
    assert [r["status"] for r in store.rows(conn, "b")] == ["carded", "queued", "queued"]


def test_cli_add_import_status_file_retry(env, capsys):
    cfg, conn = env
    conn.close()
    base = ["--output-dir", str(cfg.output_dir), "--data", str(cfg.data)]
    links = cfg.data / "links.txt"
    links.write_text("# chunk 1 of 1, 2 links\nhttps://www.tiktok.com/@a/video/1\n"
                     "https://www.instagram.com/reel/XYZ/\nhttps://example.com/nope\n", encoding="utf-8")
    assert cli.main(base + ["add", "--batch", "chrome-1", "--file", str(links), "--source", "chrome"]) == 0
    assert cli.main(base + ["import", str(FIX / "tiktok_new")]) == 0
    assert cli.main(base + ["status"]) == 0
    assert cli.main(base + ["retry", "chrome-1"]) == 0
    out = capsys.readouterr().out
    assert "Queued 2 new in batch 'chrome-1'." in out
    assert "https://example.com/nope" in out
    assert "tiktok-favourites: queued 1" in out
    assert "tiktok-likes: queued 2" in out
    assert "Not queued (not saves or likes): 1 from tiktok-other" in out
    assert "chrome-1" in out and "queued" in out
    assert "\u2014" not in out
    with pytest.raises(SystemExit):
        cli.main(base + ["add", "--batch", "../evil", "https://www.tiktok.com/@a/video/5"])


def photo_fetcher(n=12, calls=None):
    """A photo post: images and no video, like tiktok.fetch_photo."""
    def fn(url, out_dir, platform, cookies=None):
        if calls is not None:
            calls.append(url)
        d = out_dir / "images"
        d.mkdir(parents=True, exist_ok=True)
        pics = []
        for i in range(1, n + 1):
            (d / f"image_{i:02d}.jpg").write_bytes(b"jpg")
            pics.append(d / f"image_{i:02d}.jpg")
        vid = "7888888888888888888" if "vm.tiktok" in url else url.rstrip("/").rsplit("/", 1)[-1]
        return fetch.Fetched(vid, f"https://www.tiktok.com/@u/photo/{vid}", "Five bowls", "u", None, None, None,
                             images=pics)
    return fn


def test_photo_post_runs_with_every_image_in_one_card(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@u/photo/7300000000000000001")
    seen, out = [], []

    def carder(row, topics, frames, model, claude_cmd=None, cwd=None):
        seen.append((row["transcript_source"], [f.name for f in frames], all(f.exists() for f in frames)))
        return fake_carder()(row, topics, frames, model, claude_cmd, cwd)

    run(conn, cfg, out, fetcher=photo_fetcher(14), extractor=extract.extract, carder=carder)
    row = store.get(conn, "tiktok:7300000000000000001")
    assert row["status"] == "carded" and row["transcript_source"] == "images"
    assert seen == [("images", [f"image_{i:02d}.jpg" for i in range(1, 15)], True)]
    assert not cli.media_dir(cfg, "tiktok:7300000000000000001").exists()  # images deleted once carded
    assert "from images" in cfg.batch_note("b").read_text(encoding="utf-8")


def test_photo_post_whose_images_vanished_is_fetched_again(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@u/photo/7300000000000000001")
    store.transition(conn, "tiktok:7300000000000000001", "fetched")
    store.transition(conn, "tiktok:7300000000000000001", "extracted", transcript="", transcript_source="images")
    calls, out = [], []
    run(conn, cfg, out, fetcher=photo_fetcher(3, calls), extractor=extract.extract)
    assert len(calls) == 1
    assert store.get(conn, "tiktok:7300000000000000001")["status"] == "carded"


def test_tiktok_challenge_page_stops_tiktok_only(env):
    cfg, conn = env
    add(conn, "https://www.tiktok.com/@u/photo/1", "https://www.youtube.com/watch?v=aaaaaaaaaaa",
        "https://www.tiktok.com/@u/photo/2")
    calls, out = [], []
    run(conn, cfg, out, fetcher=yt_fetcher({"/photo/1": "bot check"}, calls), extractor=recording_extractor([]))
    assert [store.get(conn, k)["status"] for k in ("tiktok:1", "tiktok:2")] == ["queued", "queued"]
    assert store.get(conn, "youtube:aaaaaaaaaaa")["status"] == "carded"
    assert not any("/photo/2" in u for u, _ in calls)
    text = "\n".join(out)
    assert "Stopping the tiktok run" in text and "challenge page" in text and "YouTube" not in text


def test_short_link_to_a_photo_post_is_rekeyed_to_the_photo_url(env):
    cfg, conn = env
    add(conn, "https://vm.tiktok.com/ZMphoto1/")
    out = []
    run(conn, cfg, out, fetcher=photo_fetcher(2), extractor=extract.extract)
    row = store.get(conn, "tiktok:7888888888888888888")
    assert row["status"] == "carded"
    assert row["url"] == "https://www.tiktok.com/@u/photo/7888888888888888888"


def test_add_with_a_default_topic(env, capsys):
    cfg, conn = env
    conn.close()
    (cfg.topics_root / "Philosophy").mkdir(parents=True)  # an existing topic folder: its spelling wins
    base = ["--output-dir", str(cfg.output_dir), "--data", str(cfg.data)]
    links = cfg.data / "links.txt"
    links.write_text("https://www.tiktok.com/@a/photo/1\nhttps://www.tiktok.com/@a/video/2\n", encoding="utf-8")
    assert cli.main(base + ["add", "--batch", "phil", "--file", str(links), "--topic", "philosophy"]) == 0
    assert cli.main(base + ["add", "--batch", "other", "https://www.tiktok.com/@a/video/3"]) == 0
    assert "Queued 2 new in batch 'phil', default topic Philosophy." in capsys.readouterr().out
    conn = store.connect(cfg.db_path)
    try:
        assert [r["default_topic"] for r in store.rows(conn)] == ["Philosophy", "Philosophy", None]
        seen = []

        def carder(row, topics, frames, model, claude_cmd=None, cwd=None):
            seen.append((row["key"], row["default_topic"]))
            return fake_carder()(row, topics, frames, model, claude_cmd, cwd)

        run(conn, cfg, [], carder=carder)
        assert seen == [("tiktok:1", "Philosophy"), ("tiktok:2", "Philosophy"), ("tiktok:3", None)]
    finally:
        conn.close()
    with pytest.raises(SystemExit):
        cli.main(base + ["add", "--batch", "phil", "--topic", "  ", "https://www.tiktok.com/@a/video/4"])


# ---------- YouTube ----------

def yt_fetcher(fail=None, calls=None, chapters=None):
    def fn(url, out_dir, platform, cookies=None):
        if calls is not None:
            calls.append((url, cookies))
        for frag, kind in (fail or {}).items():
            if frag in url:
                raise fetch.FetchError(kind, f"ERROR: {kind}", platform)
        out_dir.mkdir(parents=True, exist_ok=True)
        if platform != "youtube":
            (out_dir / "video.mp4").write_bytes(b"x")
            return fetch.Fetched("1", url, "caption", "u", 30.0, out_dir / "video.mp4", None)
        subs = out_dir / "subs.en.vtt"
        subs.write_text("WEBVTT\n", encoding="utf-8")
        vid = ids.youtube_id(url)
        duration = 45.0 if vid.startswith("short") else 900.0
        return fetch.Fetched(vid, url, "Title\n\nDescription", "Some Channel", duration, None, subs,
                             chapters=chapters)
    return fn


def recording_extractor(seen):
    def fn(media_dir, duration, model_path=None, fetch_video=None):
        seen.append((media_dir.name, duration, fetch_video))
        return extract.ExtractResult("plenty of words " * 10, "subtitles")
    return fn


def test_youtube_run_stores_chapters_and_offers_video_only_for_shorts(env, monkeypatch):
    cfg, conn = env
    add(conn, "https://www.youtube.com/watch?v=long0000001", "https://youtu.be/short000001")
    seen, out = [], []
    chapters = [{"start": 0, "title": "Intro"}, {"start": 60, "title": "Main idea"}]
    run(conn, cfg, out, fetcher=yt_fetcher(chapters=chapters), extractor=recording_extractor(seen))
    long_row, short_row = store.get(conn, "youtube:long0000001"), store.get(conn, "youtube:short000001")
    assert long_row["status"] == short_row["status"] == "carded"
    assert json.loads(long_row["chapters"]) == chapters
    assert long_row["uploader"] == "Some Channel"
    assert seen[0][2] is None  # 15 minutes: never a video download
    assert callable(seen[1][2])  # a Short: video on demand, for frames


def test_youtube_never_gets_cookies_from_the_run_and_bot_wall_stops_youtube_only(env):
    cfg, conn = env
    add(conn, "https://www.youtube.com/watch?v=aaaaaaaaaaa", "https://www.tiktok.com/@a/video/1",
        "https://www.youtube.com/watch?v=bbbbbbbbbbb")
    calls, out = [], []
    run(conn, cfg, out, fetcher=yt_fetcher({"aaaaaaaaaaa": "bot check"}, calls))
    assert store.get(conn, "youtube:aaaaaaaaaaa")["status"] == "queued"
    assert store.get(conn, "youtube:bbbbbbbbbbb")["status"] == "queued"
    assert store.get(conn, "tiktok:1")["status"] == "carded"
    assert not any("bbbbbbbbbbb" in u for u, _ in calls)
    text = "\n".join(out)
    assert "Stopping the youtube run" in text and "bot check" in text
    assert "cookies.txt" not in text


def test_youtube_pacing(env):
    cfg, conn = env
    add(conn, *[f"https://youtu.be/{c * 11}" for c in "abc"])
    slept = []
    cli.run_queue(conn, cfg, echo=lambda s: None, sleep=slept.append, fetcher=yt_fetcher(),
                  extractor=recording_extractor([]), carder=fake_carder())
    assert len(slept) == 2 and all(3 <= s <= 8 for s in slept)


def test_youtube_fetched_with_subtitles_only_is_not_refetched(env):
    cfg, conn = env
    add(conn, "https://www.youtube.com/watch?v=aaaaaaaaaaa")
    store.transition(conn, "youtube:aaaaaaaaaaa", "fetched", duration=900.0)
    mdir = cli.media_dir(cfg, "youtube:aaaaaaaaaaa")
    mdir.mkdir(parents=True)
    (mdir / "subs.en.vtt").write_text("WEBVTT\n", encoding="utf-8")
    calls, out = [], []
    run(conn, cfg, out, fetcher=yt_fetcher(calls=calls), extractor=recording_extractor([]))
    assert calls == []
    assert store.get(conn, "youtube:aaaaaaaaaaa")["status"] == "carded"


def test_add_youtube_playlist(env, monkeypatch, capsys):
    cfg, conn = env
    conn.close()
    seen = []

    def fake_list(url):
        seen.append(url)
        return ["https://www.youtube.com/watch?v=aaaaaaaaaaa", "https://www.youtube.com/watch?v=bbbbbbbbbbb"]

    monkeypatch.setattr(cli.youtube, "list_playlist", fake_list)
    base = ["--output-dir", str(cfg.output_dir), "--data", str(cfg.data)]
    url = "https://www.youtube.com/playlist?list=PLabc"
    assert cli.main(base + ["add", "--batch", "yt-1", "--playlist", url]) == 0
    assert seen == [url]
    assert "Queued 2 new in batch 'yt-1'." in capsys.readouterr().out


def test_add_private_youtube_list_is_refused(env, capsys):
    cfg, conn = env
    conn.close()
    base = ["--output-dir", str(cfg.output_dir), "--data", str(cfg.data)]
    assert cli.main(base + ["add", "--batch", "yt-2", "--playlist",
                            "https://www.youtube.com/playlist?list=WL"]) == 1
    out = capsys.readouterr().out
    assert "Watch Later is private" in out and "harvest" in out


def test_add_hints_at_playlist_flag(env):
    cfg, conn = env
    out = []
    args = cli.build_parser().parse_args(["add", "--batch", "b", "https://www.youtube.com/playlist?list=PLabc"])
    cli.cmd_add(conn, cfg, args, echo=out.append)
    assert any("not recognised" in line for line in out)
    assert any("--playlist" in line for line in out)
