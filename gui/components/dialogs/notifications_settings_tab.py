"""Settings → Notifications: recent notices (in case a toast was missed) and hidden kinds."""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget
from gui.icons import with_icon

LEVEL_MARKS = {"info": "info", "success": "check", "warning": "warning", "error": "close"}


class NotificationsSettingsTab(QWidget):
    def __init__(self, app_context, parent=None):
        super().__init__(parent)
        self.service = getattr(app_context, "notification_service", None)
        layout = QVBoxLayout(self)
        intro = QLabel("Notices appear as bubbles in the bottom-right corner. The latest ones are kept "
                       "here for this session, in case one closed before you read it.", self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.recent = QListWidget(self)
        self.recent.setAccessibleName("Recent notifications")
        layout.addWidget(self.recent, 2)
        layout.addWidget(QLabel("Hidden with “Don't show again”:", self))
        self.hidden = QListWidget(self)
        self.hidden.setAccessibleName("Hidden notification kinds")
        layout.addWidget(self.hidden, 1)
        self.reset_button = QPushButton("Show all hidden notices again", self)
        self.reset_button.setToolTip("Every kind of notice you hid will be shown again")
        self.reset_button.clicked.connect(self._reset)
        layout.addWidget(self.reset_button)
        self.refresh()

    def refresh(self) -> None:
        self.recent.clear()
        self.hidden.clear()
        if self.service is None:
            self.recent.addItem("Notifications are unavailable.")
            self.reset_button.setEnabled(False)
            return
        for item in reversed(self.service.history()):
            origin = "" if item.source in ("app", "legacy") else f" [{item.source}]"
            self.recent.addItem(with_icon(QListWidgetItem(f"{item.message}{origin}"), LEVEL_MARKS.get(item.level, "info")))
        if not self.recent.count():
            self.recent.addItem("No notices yet this session.")
        keys = self.service.silenced_keys()
        for key in keys:
            self.hidden.addItem(key)
        self.reset_button.setEnabled(bool(keys))

    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)

    def _reset(self) -> None:
        if self.service is not None:
            self.service.reset_silenced()
        self.refresh()
