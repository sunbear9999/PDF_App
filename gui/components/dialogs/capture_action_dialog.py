"""The small "what should happen to this capture?" dialog shown after Data Select.

The detected kind (chart, table, or unknown) only picks the default ticks. Every action
the capture supports stays available, so a misread chart is never forced into the Data Dock.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QLabel, QVBoxLayout

from core.registries import release_availability as release
from gui.components.capability_gate import CapabilityGate
from gui.base import BaseDialog
from gui.theme.live_style import themed_style

ACTION_SAVE = "save_card"
ACTION_APPROXIMATE = "approximate"
ACTION_TABLE = "send_table"

HEADLINES = {
    "chart": "This looks like a chart.",
    "table": "This looks like a table.",
}
UNKNOWN_HEADLINE = "Couldn't tell whether this is a chart or a table."
NO_MODEL_HINT = "No vision model is set up. Install one in AI Setup to approximate chart data."
THUMB_W, THUMB_H = 320, 180


def default_actions(selection, model: str) -> set:
    """Ticks for a fresh dialog: tables with real cells go to the Data Dock, charts become a
    card (plus an approximation when a vision model exists), anything else becomes a card."""
    if selection.selection_type == "table" and selection.table_state is not None:
        return {ACTION_TABLE}
    if selection.selection_type == "chart":
        return {ACTION_SAVE} | ({ACTION_APPROXIMATE} if model else set())
    return {ACTION_SAVE}


class CaptureActionDialog(BaseDialog):
    def __init__(self, selection, model: str = "", parent=None, theme=None, app_context=None):
        super().__init__("Data Select", theme=theme, parent=parent, modal=True, delete_on_close=False)
        self.update_theme(theme or {})
        self.selection = selection
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(HEADLINES.get(selection.selection_type, UNKNOWN_HEADLINE)))
        thumb = QLabel()
        pixmap = QPixmap()
        if pixmap.loadFromData(selection.image_data or b""):
            thumb.setPixmap(pixmap.scaled(THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
            layout.addWidget(thumb)
        self.boxes = {
            ACTION_SAVE: QCheckBox("Save as a chart card on the workspace"),
            ACTION_APPROXIMATE: QCheckBox(release.label(release.CHART_DATA, "Approximate the data with a vision model")
                                          + (f": {model}" if model else "")),
            ACTION_TABLE: QCheckBox("Send the table to the Data Dock"),
        }
        self.boxes[ACTION_SAVE].setToolTip("Keeps the picture as a Chart card with its source and page or time.")
        self.boxes[ACTION_APPROXIMATE].setToolTip(
            "A local vision model reads the chart; the values open in the Data Dock marked as estimated.")
        if not model:
            self.boxes[ACTION_APPROXIMATE].setEnabled(False)
            self.boxes[ACTION_APPROXIMATE].setToolTip(NO_MODEL_HINT)
        if selection.table_state is None:
            self.boxes[ACTION_TABLE].setEnabled(False)
            self.boxes[ACTION_TABLE].setToolTip("No table cells could be read from this selection.")
        for action in default_actions(selection, model):
            self.boxes[action].setChecked(True)
        for box in self.boxes.values():
            layout.addWidget(box)
        if not model:
            hint = QLabel(NO_MODEL_HINT)
            hint.setWordWrap(True)
            hint.setObjectName("CaptureHint")
            layout.addWidget(hint)
            self.vision_gate = CapabilityGate(app_context, "ai.image_questions", parent=self)
            layout.addWidget(self.vision_gate.notice)
            hint.setVisible(self.vision_gate.available)         # the notice says it better, with a link
        base = self.styleSheet()
        themed_style(self, lambda t: base + (
            f"QCheckBox {{ color: {t.get('text_main', '#f3f6fb')}; spacing: 8px; padding: 5px 2px; }}"
            f"QCheckBox:disabled {{ color: {t.get('text_muted', '#aab4c3')}; }}"
            f"QLabel#CaptureHint {{ color: {t.get('text_muted', '#aab4c3')}; }}"), self.theme)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def chosen(self) -> set:
        return {action for action, box in self.boxes.items() if box.isEnabled() and box.isChecked()}

    def _accept_valid(self):
        if self.chosen():
            self.accept()
