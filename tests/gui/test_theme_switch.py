"""Everything on screen follows a theme change (real window, own process, own home folder), and the rules it uses."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtWidgets import QApplication, QLabel

from gui.theme.live_style import follow_theme, hold_theme, refresh_followers, themed_style, themed_text

ROOT = Path(__file__).resolve().parents[2]
RED, BLUE = {"accent": "#ff0000"}, {"accent": "#0000ff"}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_no_dock_or_dialog_keeps_the_old_theme(tmp_path):
    home = str(tmp_path)
    environment = {**os.environ, "HOME": home, "XDG_CONFIG_HOME": home + "/.config", "XDG_DATA_HOME": home + "/.local",
                   "XDG_CACHE_HOME": home + "/.cache", "PAPYRUS_DATA_DIR": home + "/papyrus", "PAPYRUS_PRELOAD_AI": "0",
                   "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    environment.pop("DISPLAY", None)
    result = subprocess.run([sys.executable, "tests/fixtures/theme_switch_run.py"], cwd=ROOT, env=environment,
                            capture_output=True, text=True, timeout=180)
    assert "PASSED" in result.stdout, (result.stdout + result.stderr)[-4000:]


def test_style_and_text_are_built_again(app):
    label = QLabel()
    themed_style(label, lambda t: f"color: {t['accent']};", RED)
    themed_text(label, lambda t: f"<b style='color:{t['accent']}'>x</b>", RED)
    assert "#ff0000" in label.styleSheet() and "#ff0000" in label.text()
    refresh_followers(BLUE)
    assert "#0000ff" in label.styleSheet() and "#0000ff" in label.text()


def test_a_later_plain_style_wins(app):
    label = QLabel()
    themed_style(label, lambda t: f"color: {t['accent']};", RED)
    label.setStyleSheet("color: green;")
    refresh_followers(BLUE)
    assert label.styleSheet() == "color: green;"


def test_a_held_theme_is_current_before_the_next_step_runs(app):
    label, seen = QLabel(), []
    label._theme = dict(RED)
    hold_theme(label, "_theme", lambda: seen.append(label._theme["accent"]))
    refresh_followers(BLUE)
    assert seen == ["#0000ff"]


def test_a_deleted_or_failing_widget_does_not_stop_the_others(app):
    deleted, failing, last = QLabel(), QLabel(), QLabel()
    seen = []
    follow_theme(deleted, lambda _t: seen.append("deleted"))
    follow_theme(failing, lambda _t: 1 / 0)
    follow_theme(last, lambda _t: seen.append("last"))
    shiboken6.delete(deleted)
    refresh_followers(BLUE)
    assert seen == ["last"]
