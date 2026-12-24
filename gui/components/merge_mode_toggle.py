"""Switch merge suggestions between name rules and meaning (the entity index).

Shared by the decision panel's "Suggested merges" list and the "Possible
duplicate entities" review queue, so both follow one remembered choice. The
choice is an app-wide UI preference (QSettings). When meaning mode cannot run
(no embedding model, names not indexed yet) the service says why; the toggle
shows that reason and asks again on the next load, so it recovers by itself.
"""
from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import QComboBox

from core.services.intelligence.semantic_merge import MODE_MEANING, MODE_NAMES, MODES

SETTINGS_ORG, SETTINGS_APP = "PDFMultitool", "Workspace"
SETTING_KEY = "intelligence/merge_suggestion_mode"
LABELS = {MODE_NAMES: "By name", MODE_MEANING: "By meaning"}
TIPS = {
    MODE_NAMES: "Suggest entities whose names look alike: same name, one inside the other, initials, close spelling.",
    MODE_MEANING: "Suggest entities whose names mean nearly the same (synonyms, translations), from the entity index. "
                  "Different people in one field can look alike: check before merging.",
}


def saved_mode() -> str:
    value = str(QSettings(SETTINGS_ORG, SETTINGS_APP).value(SETTING_KEY, MODE_NAMES) or MODE_NAMES)
    return value if value in MODES else MODE_NAMES


class MergeModeToggle(QComboBox):
    mode_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAccessibleName("Merge suggestions by")
        for mode in MODES:
            self.addItem(LABELS[mode], mode)
            self.setItemData(self.count() - 1, TIPS[mode], Qt.ItemDataRole.ToolTipRole)
        self.setCurrentIndex(max(0, self.findData(saved_mode())))
        self._unavailable = ""
        self._describe()
        self.currentIndexChanged.connect(self._changed)

    def mode(self) -> str:
        return self.currentData() or MODE_NAMES

    def set_unavailable(self, reason: str) -> None:
        """Show why meaning mode found nothing to suggest ("" once it works)."""
        self._unavailable = reason or ""
        self._describe()

    def _changed(self, *_):
        QSettings(SETTINGS_ORG, SETTINGS_APP).setValue(SETTING_KEY, self.currentData() or MODE_NAMES)
        self._describe()
        self.mode_changed.emit(self.mode())

    def _describe(self) -> None:
        tip = TIPS.get(self.currentData() or MODE_NAMES, "")
        if self._unavailable:
            tip += f"\n\nBy meaning is unavailable: {self._unavailable}"
        self.setToolTip(tip)
