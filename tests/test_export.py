import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from saved_videos import cli, config, export, ids, render, store

NOW = datetime(2026, 3, 4, 9, 30)


def add_card(conn, url, title, topic, keep=True, batch="b1", uploader="someone", details=("one detail",),
             summary="Short summary.", status="carded"):
    ref = ids.normalise(url)
    store.add(conn, ref, batch=batch, saved_at="2026-03-04T10:00:00Z")
    store.transition(conn, ref.key, "fetched", uploader=uploader)
    store.transition(conn, ref.key, "extracted", transcript="t", transcript_source="subtitles")
    card = {"title": title, "topic": topic, "summary": summary, "details": list(details),
            "keep": keep, "reason": "why", "language": "English"}
    store.transition(conn, ref.key, "carded", card_json=json.dumps(card, ensure_ascii=False),
                     keep=int(keep), topic=topic)
    if status != "carded":
        store.transition(conn, ref.key, status)
    return ref.key


@pytest.fixture
def env(tmp_path):
    cfg = config.load(output_dir=tmp_path / "out", data=tmp_path / "data")
    conn = store.connect(cfg.db_path)
    add_card(conn, "https://www.tiktok.com/@chef.anna/video/1", "Chilli oil noodles", "Cooking", uploader="chef.anna",
             details=["200 g wheat noodles", "60 ml oil"], summary="A quick noodle recipe <b>with</b> chilli oil.")
    add_card(conn, "https://www.youtube.com/watch?v=aaaaaaaaaaa", "How sorting networks work", "Computing",
             uploader="Some Channel", details=["Bitonic sort", "Depth O(log² n)"])
    add_card(conn, "https://www.instagram.com/reel/CAT/", "Funny cat", "Pets", keep=False, uploader="cats.daily")
    add_card(conn, "https://www.tiktok.com/@xi/video/2", "台北夜市小吃", "Travel", uploader="xi",
             summary="三家夜市小吃，附地址。", details=["士林夜市 (?)"])
    add_card(conn, "https://www.tiktok.com/@a/video/3", "Dumplings", "Cooking", batch="b2", status="filed")
    store.add(conn, ids.normalise("https://www.tiktok.com/@a/video/4"), batch="b1")  # still queued
    bad = ids.normalise("https://www.tiktok.com/@a/video/5")
    store.add(conn, bad, batch="b1")
    store.transition(conn, bad.key, "failed", error="removed")
    yield cfg, conn
    conn.close()


def test_collect_takes_cards_only_and_groups_by_topic(env):
    cfg, conn = env
    entries = export.collect(conn, cfg, "b1")
    assert [e.key for e in entries] == ["tiktok:1", "youtube:aaaaaaaaaaa", "instagram:CAT", "tiktok:2"]
    groups = export.grouped(entries)
    assert [t for t, _ in groups] == ["Computing", "Cooking", "Pets", "Travel"]
    yt = entries[1]
    assert (yt.platform, yt.creator, yt.byline) == ("YouTube", "Some Channel", "YouTube · Some Channel")
    assert entries[0].byline == "TikTok · @chef.anna"
    assert [e.key for e in export.collect(conn, cfg, "b1", kept_only=True)] == \
        ["tiktok:1", "youtube:aaaaaaaaaaa", "tiktok:2"]
    assert {e.key for e in export.collect(conn, cfg, None)} >= {"tiktok:3", "tiktok:1"}


def test_html_is_self_contained_and_printable(env):
    cfg, conn = env
    path, n = export.export(conn, cfg, "b1", "html", now=NOW)
    assert n == 4
    assert path == cfg.output_dir / "exports" / "b1.html"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert "<style>" in text and "@media print" in text and "@page" in text
    assert not re.search(r"<script|<link|<img|@import|url\(", text, re.I)
    # Every http(s) reference is a card link, never an asset.
    assert set(re.findall(r'href="(https?://[^"]+)"', text)) == {
        "https://www.tiktok.com/@chef.anna/video/1", "https://www.youtube.com/watch?v=aaaaaaaaaaa",
        "https://www.instagram.com/reel/CAT/", "https://www.tiktok.com/@xi/video/2"}
    assert "<title>Saved videos: b1</title>" in text
    assert "4 cards in 4 topics · exported 4 Mar 2026" in text
    assert text.index("<h2>Computing") < text.index("<h2>Cooking") < text.index("<h2>Pets") < text.index("<h2>Travel")
    assert "<h3>Chilli oil noodles</h3>" in text
    assert '<span class="platform tiktok">TikTok</span> · @chef.anna' in text
    assert ">tiktok.com/@chef.anna/video/1</a>" in text
    assert "A quick noodle recipe &lt;b&gt;with&lt;/b&gt; chilli oil." in text
    assert "<li>200 g wheat noodles</li>" in text
    assert "台北夜市小吃" in text and "三家夜市小吃，附地址。" in text and "<li>士林夜市 (?)</li>" in text
    assert "Microsoft YaHei" in text  # a CJK font in the stack
    assert "\u2014" not in text
    assert "removed" not in text and "video/4" not in text and "video/5" not in text


def test_kept_only_reads_ticks_from_the_batch_note(env):
    cfg, conn = env
    note = render.write_batch_note(conn, cfg, "b1", topics=[])
    text = note.read_text(encoding="utf-8")
    note.write_text(text.replace("- [x] keep <!-- sv:tiktok:1 -->", "- [ ] keep <!-- sv:tiktok:1 -->"),
                    encoding="utf-8")
    path, n = export.export(conn, cfg, "b1", "html", kept_only=True, now=NOW)
    assert path.name == "b1-kept.html" and n == 2
    html = path.read_text(encoding="utf-8")
    assert "Chilli oil noodles" not in html and "Funny cat" not in html
    assert "kept cards only" in html


def test_out_may_be_a_file_or_a_folder(env, tmp_path):
    cfg, conn = env
    path, _ = export.export(conn, cfg, None, "html", out=tmp_path / "digest.html")
    assert path == tmp_path / "digest.html" and path.exists()
    folder = tmp_path / "exports-here"
    folder.mkdir()
    path, n = export.export(conn, cfg, None, "html", out=folder)
    assert path == folder / "all-batches.html" and n == 5
    assert "Saved videos: all batches" in path.read_text(encoding="utf-8")


def test_nothing_to_export(tmp_path):
    cfg = config.load(output_dir=tmp_path / "out", data=tmp_path / "data")
    conn = store.connect(cfg.db_path)
    try:
        assert export.export(conn, cfg, None, "html") == (None, 0)
    finally:
        conn.close()


def test_docx(env):
    docx = pytest.importorskip("docx")
    cfg, conn = env
    path, n = export.export(conn, cfg, "b1", "docx", now=NOW)
    assert path.suffix == ".docx" and n == 4
    doc = docx.Document(str(path))
    paras = [(p.style.name, p.text) for p in doc.paragraphs]
    assert paras[0] == ("Title", "Saved videos: b1")
    headings1 = [t for s, t in paras if s == "Heading 1"]
    assert headings1 == ["Computing (1)", "Cooking (1)", "Pets (1)", "Travel (1)"]
    assert ("Heading 2", "台北夜市小吃") in paras
    assert ("List Bullet", "200 g wheat noodles") in paras
    assert any(t == "TikTok · @chef.anna" for _, t in paras)
    assert any(t == "A quick noodle recipe <b>with</b> chilli oil." for _, t in paras)
    targets = {r.target_ref for r in doc.part.rels.values() if r.is_external}
    assert "https://www.youtube.com/watch?v=aaaaaaaaaaa" in targets
    assert doc.core_properties.title == "Saved videos: b1"
    assert doc.core_properties.author == "saved-videos"
    with zipfile.ZipFile(path) as z:
        assert "tiktok.com/@chef.anna/video/1" in z.read("word/document.xml").decode("utf-8")


needs_browser = pytest.mark.skipif(export.find_browser() is None, reason="no Edge, Chrome or Chromium")


@needs_browser
def test_pdf(env):
    cfg, conn = env
    path, n = export.export(conn, cfg, "b1", "pdf", now=NOW)
    assert path.suffix == ".pdf" and n == 4
    data = path.read_bytes()
    assert data.startswith(b"%PDF-") and len(data) > 2000


def test_pdf_without_a_browser_suggests_html_or_docx(env, monkeypatch, capsys):
    cfg, conn = env
    monkeypatch.setattr(export, "find_browser", lambda *a, **k: None)
    with pytest.raises(export.ExportError, match="--format html or --format docx"):
        export.export(conn, cfg, "b1", "pdf")
    args = cli.build_parser().parse_args(["export", "b1", "--format", "pdf"])
    out = []
    assert cli.cmd_export(conn, cfg, args, echo=out.append) == 1
    assert "none was found" in out[0]


def test_pdf_when_the_browser_writes_nothing(tmp_path):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        assert kw["encoding"] == "utf-8" and kw["errors"] == "replace"

        class P:
            stdout, stderr, returncode = "", "boom", 1
        return P()

    with pytest.raises(export.ExportError, match="did not write a PDF: boom"):
        export.write_pdf(tmp_path / "x.pdf", "<p>x</p>", browser="fakebrowser", run=fake_run, wait=0.3)
    cmd = calls[0]
    assert cmd[0] == "fakebrowser" and "--headless" in cmd
    assert any(c.startswith("--print-to-pdf=") for c in cmd)
    assert "--no-pdf-header-footer" in cmd  # no file path or date printed on the pages
    profile = next(c for c in cmd if c.startswith("--user-data-dir="))
    assert "saved-videos-pdf-" in profile  # a fresh temporary profile, never the user's own
    assert cmd[-1].startswith("file:")


def test_find_browser_per_platform():
    win_env = {"ProgramFiles(x86)": r"C:\PF86", "ProgramFiles": r"C:\PF", "LOCALAPPDATA": r"C:\U\AppData\Local"}
    chrome = str(Path(r"C:\PF") / r"Google\Chrome\Application\chrome.exe")
    assert export.find_browser("win32", win_env, which=lambda n: None, isfile=lambda p: p == chrome) == chrome
    edge = str(Path(r"C:\PF86") / r"Microsoft\Edge\Application\msedge.exe")
    assert export.find_browser("win32", win_env, which=lambda n: None,
                               isfile=lambda p: p in (chrome, edge)) == edge
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    assert export.find_browser("darwin", {"HOME": "/Users/x"}, which=lambda n: None,
                               isfile=lambda p: p == mac) == mac
    assert export.find_browser("linux", {}, which=lambda n: "/usr/bin/chromium" if n == "chromium" else None,
                               isfile=lambda p: False) == "/usr/bin/chromium"
    assert export.find_browser("linux", {}, which=lambda n: None, isfile=lambda p: False) is None
    assert export.find_browser("linux", {"SAVED_VIDEOS_BROWSER": "/opt/b"}, which=lambda n: None,
                               isfile=lambda p: p == "/opt/b") == "/opt/b"


def test_cli_export(env, capsys):
    cfg, conn = env
    conn.close()
    base = ["--output-dir", str(cfg.output_dir), "--data", str(cfg.data)]
    out_file = cfg.output_dir / "d.html"
    assert cli.main(base + ["export", "b1", "--out", str(out_file)]) == 0
    assert cli.main(base + ["export", "--all", "--kept-only", "--format", "docx"]) == 0
    assert cli.main(base + ["export", "nope"]) == 1
    out = capsys.readouterr().out
    assert f"Exported 4 cards to {out_file}" in out
    assert f"Exported 4 cards to {cfg.output_dir / 'exports' / 'all-batches-kept.docx'}" in out
    assert "No batch called 'nope'." in out
    with pytest.raises(SystemExit):
        cli.main(base + ["export"])
    with pytest.raises(SystemExit):
        cli.main(base + ["export", "b1", "--all"])
