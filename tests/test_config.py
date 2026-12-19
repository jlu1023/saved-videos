from pathlib import Path

import pytest

from saved_videos import card, cli, config, render


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_without_a_config_file():
    cfg = config.load()
    assert cfg.source is None
    assert cfg.output_dir == config.ROOT / "output"
    assert cfg.data == config.ROOT / "data"
    assert cfg.batch_note("b") == config.ROOT / "output" / "inbox" / "b.md"
    assert cfg.topic_note("Cooking") == config.ROOT / "output" / "topics" / "Cooking" / "Saved videos.md"
    assert cfg.archive_note("b") == config.ROOT / "output" / "archive" / "b.md"
    assert cfg.whisper_model == "small"
    assert cfg.model == "sonnet"
    assert cfg.extra_topics == ()


def test_repository_config_file_is_read_when_present(tmp_path, monkeypatch):
    f = write(tmp_path / "repo" / "config.toml", 'output_dir = "notes"\nclaude_model = "opus"\n')
    monkeypatch.setattr(config, "CONFIG_FILE", f)
    cfg = config.load()
    assert cfg.source == f
    assert cfg.output_dir == tmp_path / "repo" / "notes"  # relative to the file's folder
    assert cfg.model == "opus"


def test_every_key_and_nested_folders(tmp_path):
    f = write(tmp_path / "cfg" / "settings.toml", "\n".join([
        f"output_dir = '{tmp_path / 'My Vault'}'",  # a literal string: backslashes stay as they are
        'inbox_dir = "Queue/Videos"',
        'topics_dir = "Hobbies"',
        'topic_note_name = "Clips.md"',
        'archive_dir = "_old/Videos"',
        'whisper_model = "./models/whisper-small"',
        'claude_model = "haiku"',
        'extra_topics = ["Cooking", " Travel ", ""]',
    ]))
    cfg = config.load(config_file=f)
    vault = tmp_path / "My Vault"
    assert cfg.batch_note("b1") == vault / "Queue" / "Videos" / "b1.md"
    assert cfg.topic_note("Chess") == vault / "Hobbies" / "Chess" / "Clips.md"
    assert cfg.archive_note("b1") == vault / "_old" / "Videos" / "b1.md"
    assert cfg.topic_note_hint() == "Hobbies/<Topic>/Clips.md"
    assert Path(cfg.whisper_model) == tmp_path / "cfg" / "models" / "whisper-small"
    assert cfg.model == "haiku"
    assert cfg.extra_topics == ("Cooking", "Travel")


def test_exports_default_under_output_and_can_live_elsewhere(tmp_path):
    cfg = config.load(output_dir=tmp_path / "notes", config_file=None)
    assert cfg.exports == tmp_path / "notes" / "exports"
    elsewhere = tmp_path / "somewhere else"
    conf = write(tmp_path / "c.toml", f'export_dir = "{elsewhere.as_posix()}"\n')
    cfg = config.load(output_dir=tmp_path / "notes", config_file=conf)
    assert cfg.exports == elsewhere  # an absolute export_dir keeps exports out of the notes
    from saved_videos import export
    assert export.default_path(cfg, "b", "pdf", False) == elsewhere / "b.pdf"


def test_absolute_review_folders_stay_outside_the_notes(tmp_path):
    # Unreviewed cards kept out of the notes folder: absolute inbox_dir and archive_dir are used
    # as they are, while topics_dir stays inside output_dir.
    import json

    from saved_videos import filing, ids, store

    notes, review = tmp_path / "notes", tmp_path / "review queue"
    conf = write(tmp_path / "cfg" / "config.toml", "\n".join([
        f"output_dir = '{notes}'",
        f"inbox_dir = '{review / 'inbox'}'",
        f"archive_dir = '{review / 'archive'}'",
        'topics_dir = "topics"',
    ]))
    cfg = config.load(data=tmp_path / "data", config_file=conf)
    assert cfg.batch_note("b1") == review / "inbox" / "b1.md"
    assert cfg.archive_note("b1") == review / "archive" / "b1.md"
    assert cfg.topic_note("Chess") == notes / "topics" / "Chess" / "Saved videos.md"

    # End to end: the note is written, reviewed and filed without touching the notes folder,
    # apart from the topic note.
    conn = store.connect(cfg.db_path)
    try:
        ref = ids.normalise("https://www.tiktok.com/@a/video/1")
        store.add(conn, ref, batch="b1")
        store.transition(conn, ref.key, "fetched")
        store.transition(conn, ref.key, "extracted", transcript="t", transcript_source="whisper")
        c = {"title": "Opening trap", "topic": "Chess", "summary": "S.", "details": [], "keep": True,
             "reason": "r", "language": "English"}
        store.transition(conn, ref.key, "carded", card_json=json.dumps(c), keep=1, topic="Chess")
        assert render.write_batch_note(conn, cfg, "b1") == review / "inbox" / "b1.md"
        assert not notes.exists()
        rep = filing.file_batch(conn, cfg, "b1")
    finally:
        conn.close()
    assert rep.archived == review / "archive" / "b1.md" and rep.archived.exists()
    assert not (review / "inbox" / "b1.md").exists()
    assert sorted(p.relative_to(notes).as_posix() for p in notes.rglob("*") if p.is_file()) == \
        ["topics/Chess/Saved videos.md"]


def test_flags_win_over_the_file(tmp_path):
    f = write(tmp_path / "config.toml", 'output_dir = "from-file"\nclaude_model = "opus"\n')
    cfg = config.load(output_dir=tmp_path / "from-flag", data=tmp_path / "d", model="haiku", config_file=f)
    assert cfg.output_dir == tmp_path / "from-flag"
    assert cfg.data == tmp_path / "d"
    assert cfg.model == "haiku"


@pytest.mark.parametrize("value,is_path", [
    ("small", False), ("large-v3", False), ("Systran/faster-whisper-small", False),
    ("./models/small", True), ("~/models/small", True), ("/opt/models/small", True),
    ("C:\\models\\small", True), ("C:/models/small", True), ("models\\small", True),
])
def test_whisper_model_name_or_path(value, is_path):
    assert config._looks_like_path(value) is is_path


@pytest.mark.parametrize("text,message", [
    ('vault = "x"\n', "unknown setting(s) vault"),
    ('output_dir = 3\n', "output_dir must be a non-empty string"),
    ('inbox_dir = ""\n', "inbox_dir must be a non-empty string"),
    ('extra_topics = "Cooking"\n', "extra_topics must be a list of strings"),
    ('topic_note_name = "a/b.md"\n', "topic_note_name is a file name"),
    ('output_dir = "unclosed\n', "not valid TOML"),
])
def test_bad_config_files_explain_themselves(tmp_path, text, message):
    f = write(tmp_path / "config.toml", text)
    with pytest.raises(config.ConfigError, match=message.replace("(", r"\(").replace(")", r"\)")):
        config.load(config_file=f)


def test_named_config_file_must_exist(tmp_path):
    with pytest.raises(config.ConfigError, match="No config file"):
        config.load(config_file=tmp_path / "missing.toml")


def test_cli_reports_config_errors(tmp_path, capsys):
    f = write(tmp_path / "config.toml", 'nonsense = 1\n')
    assert cli.main(["--config", str(f), "--data", str(tmp_path / "data"), "status"]) == 2
    assert "unknown setting(s) nonsense" in capsys.readouterr().err


def test_cli_status_shows_settings_and_output_folder(tmp_path, capsys):
    f = write(tmp_path / "config.toml", 'output_dir = "notes"\n')
    assert cli.main(["--config", str(f), "--data", str(tmp_path / "data"), "status"]) == 0
    out = capsys.readouterr().out
    assert f"Settings: {f}" in out
    assert f"Output folder: {tmp_path / 'notes'}" in out


def test_topics_are_folders_plus_extra_topics(tmp_path):
    cfg = config.load(output_dir=tmp_path, config_file=write(
        tmp_path / "config.toml", 'extra_topics = ["cooking", "Travel"]\n'))
    for name in ("Cooking", "Chess", ".obsidian", "_templates"):
        (cfg.topics_root / name).mkdir(parents=True)
    (cfg.topics_root / "notes.md").write_text("x", encoding="utf-8")
    assert config.topics(cfg) == ["Chess", "Cooking", "Travel"]


def test_topics_without_a_topics_folder(tmp_path):
    assert config.topics(config.load(output_dir=tmp_path)) == []
    prompt = card.build_prompt({"platform": "tiktok", "url": "u"}, [], [])
    assert "one short Title Case topic" in prompt and "existing topics" not in prompt


def test_batch_note_header_names_the_configured_topic_note():
    text = render.render_batch("b1", [], "Hobbies/<Topic>/Clips.md")
    assert "`Hobbies/<Topic>/Clips.md`" in text
