"""Tests never read the real config.toml: every test sees a repository with no config file."""

import pytest

from saved_videos import config


@pytest.fixture(autouse=True)
def no_real_config(tmp_path_factory, monkeypatch):
    missing = tmp_path_factory.mktemp("no-config") / "config.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", missing)
    monkeypatch.delenv("SAVED_VIDEOS_CLAUDE", raising=False)
    monkeypatch.delenv("SAVED_VIDEOS_BROWSER", raising=False)
