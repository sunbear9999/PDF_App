"""The merge-suggestion mode is remembered and reports, but never locks, an unavailable meaning mode."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from gui.components import merge_mode_toggle as toggle_module
from gui.components.merge_mode_toggle import MergeModeToggle


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


@pytest.fixture
def isolated_settings(monkeypatch):
    monkeypatch.setattr(toggle_module, "SETTINGS_ORG", "PapyrusTests")      # never touch the user's preference
    QSettings("PapyrusTests", toggle_module.SETTINGS_APP).clear()
    yield
    QSettings("PapyrusTests", toggle_module.SETTINGS_APP).clear()


def test_choice_is_remembered_and_unavailable_reason_is_only_shown(app, isolated_settings):
    first = MergeModeToggle()
    seen = []
    first.mode_changed.connect(seen.append)
    first.setCurrentIndex(first.findData("meaning"))
    assert seen == ["meaning"] and MergeModeToggle().mode() == "meaning"
    first.set_unavailable("No entity-name vectors yet.")
    assert first.isEnabled() and first.mode() == "meaning" and "No entity-name vectors" in first.toolTip()
    first.set_unavailable("")
    assert "No entity-name vectors" not in first.toolTip()
