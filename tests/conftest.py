"""Tests never read the real config.toml (every test sees a repository with no config file)
and never touch the network: the logged-out web session refuses to start."""

import pytest

from saved_videos import config, guest, instagram


@pytest.fixture(autouse=True)
def no_real_config(tmp_path_factory, monkeypatch):
    missing = tmp_path_factory.mktemp("no-config") / "config.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", missing)
    monkeypatch.delenv("SAVED_VIDEOS_CLAUDE", raising=False)
    monkeypatch.delenv("SAVED_VIDEOS_BROWSER", raising=False)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse():
        raise AssertionError("a test tried to open a real web session; pass http= a fake")

    monkeypatch.setattr(guest, "session", refuse)
    monkeypatch.setattr(instagram, "FALLBACK_PAUSE", (0.0, 0.0))
