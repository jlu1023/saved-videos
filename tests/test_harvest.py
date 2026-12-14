import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_harvest_snippet_on_fake_virtualised_grid():
    p = subprocess.run(["node", str(ROOT / "tests" / "harvest_harness.js"), str(ROOT / "harvest" / "harvest.js")],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    assert p.returncode == 0, p.stderr + p.stdout
    assert "harvest ok" in p.stdout
