"""Every dock in the real window on small screens (own process, own home folder)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_no_dock_cuts_off_a_button_at_960x493(tmp_path):
    home = str(tmp_path)
    environment = {**os.environ, "HOME": home, "XDG_CONFIG_HOME": home + "/.config", "XDG_DATA_HOME": home + "/.local",
                   "XDG_CACHE_HOME": home + "/.cache", "PAPYRUS_DATA_DIR": home + "/papyrus", "PAPYRUS_PRELOAD_AI": "0",
                   "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    result = subprocess.run([sys.executable, "tests/fixtures/small_screen_run.py"], cwd=ROOT, env=environment,
                            capture_output=True, text=True, timeout=120)
    assert "PASSED" in result.stdout, (result.stdout + result.stderr)[-4000:]
