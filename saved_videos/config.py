"""Settings, in order of precedence: command-line flags, then `config.toml`, then defaults.

`config.toml` sits at the repository root and is gitignored; `config.example.toml` lists every
key. Relative paths in the file are read from the file's own folder; relative paths given as
flags are read from the current folder.

Notes are written under `output_dir`:

    <output_dir>/<inbox_dir>/<batch>.md                      cards to review
    <output_dir>/<topics_dir>/<Topic>/<topic_note_name>      filed cards, one note per topic
    <output_dir>/<archive_dir>/<batch>.md                    reviewed batch notes

Topics offered to Claude are the subfolder names of `<output_dir>/<topics_dir>` plus
`extra_topics`.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePath

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "config.toml"
DEFAULT_MODEL = "sonnet"
DEFAULT_WHISPER_MODEL = "small"

DEFAULTS = {
    "output_dir": "./output",
    "inbox_dir": "inbox",
    "topics_dir": "topics",
    "topic_note_name": "Saved videos.md",
    "archive_dir": "archive",
    "export_dir": "exports",
    "whisper_model": DEFAULT_WHISPER_MODEL,
    "claude_model": DEFAULT_MODEL,
    "extra_topics": [],
}
_UNSET = object()


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    output_dir: Path
    data: Path
    inbox_dir: Path = Path(DEFAULTS["inbox_dir"])
    topics_dir: Path = Path(DEFAULTS["topics_dir"])
    topic_note_name: str = DEFAULTS["topic_note_name"]
    archive_dir: Path = Path(DEFAULTS["archive_dir"])
    export_dir: Path = Path(DEFAULTS["export_dir"])  # relative to output_dir, or absolute
    whisper_model: str = DEFAULT_WHISPER_MODEL  # a folder path, or a model name faster-whisper downloads
    model: str = DEFAULT_MODEL
    extra_topics: tuple[str, ...] = ()
    claude_bin: str = "claude"
    source: Path | None = field(default=None, compare=False)  # the config file read, if any

    @property
    def db_path(self) -> Path:
        return self.data / "state.db"

    @property
    def media_dir(self) -> Path:
        return self.data / "media"

    @property
    def logs_dir(self) -> Path:
        return self.data / "logs"

    @property
    def cookies_path(self) -> Path:
        # Only ever handed to yt-dlp as a path. Never opened, printed or copied here.
        return self.data / "cookies.txt"

    @property
    def inbox(self) -> Path:
        return self.output_dir / self.inbox_dir

    @property
    def topics_root(self) -> Path:
        return self.output_dir / self.topics_dir

    @property
    def archive(self) -> Path:
        return self.output_dir / self.archive_dir

    @property
    def exports(self) -> Path:
        return self.output_dir / self.export_dir

    def batch_note(self, batch: str) -> Path:
        return self.inbox / f"{batch}.md"

    def archive_note(self, batch: str) -> Path:
        return self.archive / f"{batch}.md"

    def topic_note(self, topic: str) -> Path:
        return self.topics_root / topic / self.topic_note_name

    def topic_note_hint(self) -> str:
        """Where filed cards go, for the batch note header: `topics/<Topic>/Saved videos.md`."""
        return f"{PurePath(self.topics_dir).as_posix()}/<Topic>/{self.topic_note_name}"


def _looks_like_path(value: str) -> bool:
    """A whisper model given as a folder rather than a name such as `small`."""
    return (value.startswith((".", "~", "/")) or "\\" in value or PurePath(value).is_absolute()
            or (len(value) > 1 and value[1] == ":"))


def _resolve(value: str, base: Path) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else base / p


def read_file(path: Path) -> dict:
    """The settings in a config file, checked. Raises ConfigError with a readable message."""
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except OSError as e:
        raise ConfigError(f"Couldn't read {path}: {e.strerror or e}")
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}")
    unknown = sorted(set(data) - set(DEFAULTS))
    if unknown:
        raise ConfigError(f"{path}: unknown setting(s) {', '.join(unknown)}. "
                          f"Known: {', '.join(DEFAULTS)}.")
    for key, value in data.items():
        if key == "extra_topics":
            if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
                raise ConfigError(f"{path}: extra_topics must be a list of strings")
        elif not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{path}: {key} must be a non-empty string")
    name = data.get("topic_note_name")
    if name is not None and ("/" in name or "\\" in name):
        raise ConfigError(f"{path}: topic_note_name is a file name, not a path")
    return data


def load(output_dir: str | os.PathLike | None = None, data: str | os.PathLike | None = None,
         model: str | None = None, whisper_model: str | None = None,
         config_file: str | os.PathLike | None = _UNSET) -> Config:
    """Settings from flags (the arguments), then the config file, then defaults.

    `config_file` defaults to `config.toml` at the repository root, read only if it exists;
    a file named explicitly must exist. Pass None to ignore config files altogether.
    """
    settings, base, source = dict(DEFAULTS), ROOT, None
    if config_file is _UNSET:
        path = CONFIG_FILE if CONFIG_FILE.is_file() else None
    elif config_file is None:
        path = None
    else:
        path = Path(config_file)
        if not path.is_file():
            raise ConfigError(f"No config file at {path}")
    if path is not None:
        settings.update(read_file(path))
        base, source = path.resolve().parent, path

    out = Path(output_dir) if output_dir else _resolve(settings["output_dir"], base)
    whisper = whisper_model or settings["whisper_model"]
    if _looks_like_path(whisper):
        whisper = str(_resolve(whisper, base if not whisper_model else Path.cwd()))
    return Config(
        output_dir=out,
        data=Path(data) if data else ROOT / "data",
        inbox_dir=Path(settings["inbox_dir"]),
        topics_dir=Path(settings["topics_dir"]),
        topic_note_name=settings["topic_note_name"],
        archive_dir=Path(settings["archive_dir"]),
        export_dir=Path(settings["export_dir"]).expanduser(),
        whisper_model=whisper,
        model=model or settings["claude_model"],
        extra_topics=tuple(t.strip() for t in settings["extra_topics"] if t.strip()),
        claude_bin=os.environ.get("SAVED_VIDEOS_CLAUDE") or "claude",
        source=source,
    )


def topics(cfg: Config) -> list[str]:
    """Subfolder names of the topics folder plus `extra_topics`, sorted, without repeats."""
    names: list[str] = []
    root = cfg.topics_root
    if root.is_dir():
        names = [p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))]
    seen = {n.lower() for n in names}
    for t in cfg.extra_topics:
        if t.lower() not in seen:
            names.append(t)
            seen.add(t.lower())
    return sorted(names)


def atomic_write(path: Path, text: str) -> None:
    """Write text via a temp file in the same folder, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)
