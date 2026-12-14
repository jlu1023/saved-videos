"""The leak check: run only where the gitignored markers file exists (never on CI)."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_public.py"
MARKERS = ROOT / "private" / "leak-markers.txt"


@pytest.mark.skipif(not MARKERS.is_file(), reason="no private/leak-markers.txt")
def test_no_private_markers_in_files_or_history():
    p = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, encoding="utf-8", errors="replace",
                       timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr


def test_check_public_finds_markers_in_a_scratch_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                       encoding="utf-8", errors="replace")

    git("init", "-q")
    git("config", "user.name", "Someone")
    git("config", "user.email", "someone@example.org")
    (repo / "notes.md").write_text("line one\nsee C:/Users/Pat/Secret Notes here\n", encoding="utf-8")
    (repo / "pat-plan.txt").write_text("nothing\n", encoding="utf-8")
    (repo / "clean.txt").write_text("all fine\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "Add Pat's notes")
    markers = tmp_path / "markers.txt"
    markers.write_text("# a comment\nC:\\Users\\Pat\nsecret notes\npat\nsomeone@example.org\n\n", encoding="utf-8")

    def check(*extra):
        return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--markers", str(markers), *extra],
                              capture_output=True, encoding="utf-8", errors="replace", timeout=120)

    p = check()
    assert p.returncode == 1
    out = p.stdout
    assert "notes.md:2: marker 2 ('C:\\\\Users\\\\Pat')" in out  # backslash marker matches a forward-slash path
    assert "notes.md:2: marker 3 ('secret notes')" in out
    assert "pat-plan.txt: file path has marker 4 ('pat')" in out
    assert "message: marker 4" in out
    assert "author email: marker 5" in out and "committer email: marker 5" in out
    assert "someone@example.org" not in out  # email markers are never printed
    assert "clean.txt" not in out

    p = check("--no-history")
    assert p.returncode == 1 and "commit " not in p.stdout

    markers.write_text("nowhere-to-be-found\n", encoding="utf-8")
    p = check()
    assert p.returncode == 0 and "no hits" in p.stdout

    p = check("--markers", str(tmp_path / "missing.txt"))
    assert p.returncode == 2
