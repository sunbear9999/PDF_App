"""The Methodology Library end to end in the real window (own process, own home folder, no real model)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_grounded_brainstorm_library_and_sharing_in_the_real_window(tmp_path):
    home = str(tmp_path)
    environment = {**os.environ, "HOME": home, "XDG_CONFIG_HOME": home + "/.config", "XDG_DATA_HOME": home + "/.local",
                   "XDG_CACHE_HOME": home + "/.cache", "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    result = subprocess.run([sys.executable, "tests/fixtures/methodology_app_run.py", home], cwd=ROOT, env=environment,
                            capture_output=True, text=True, timeout=150)
    assert result.returncode == 0, (result.stdout + result.stderr)[-6000:]
    assert "PASSED" in result.stdout
