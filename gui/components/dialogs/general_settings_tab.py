"""Settings → General: what happens when Papyrus starts."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QVBoxLayout, QWidget

from core.events.domains.help_events import HelpIntent, HelpPayload
from gui.help.welcome_center import set_shows_at_startup, shows_at_startup


class GeneralSettingsTab(QWidget):
    def __init__(self, app_context, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.welcome = QCheckBox("Show the Welcome Center when Papyrus starts", self)
        self.welcome.toggled.connect(set_shows_at_startup)
        layout.addWidget(self.welcome)
        note = QLabel("The Welcome Center leads to the guided walkthroughs, the example project, AI Setup and Help. "
                      "It is always in the Help menu too.", self)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.open_now = QPushButton("Open the Welcome Center", self)
        self.open_now.clicked.connect(lambda: app_context.bus.help_action_requested.emit(
            HelpIntent.SHOW_WELCOME, HelpPayload()))
        layout.addWidget(self.open_now, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.welcome.setChecked(shows_at_startup())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.welcome.setChecked(shows_at_startup())
