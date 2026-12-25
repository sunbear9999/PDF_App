"""The line in the chat that says which board changes are suggested, with the button that opens the review."""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

from core.services.knowledge.board_proposals import is_empty
from gui.icons import with_icon


def summary(proposal) -> str:
    counts = (("cards", "new card"), ("edits", "change"), ("links", "connection"))
    parts = [f"{len(proposal[key])} {noun}{'' if len(proposal[key]) == 1 else 's'}" for key, noun in counts if proposal.get(key)]
    return "Suggested for your board: " + ", ".join(parts)


class BoardChangesBubble(QFrame):
    def __init__(self, proposal, app_context=None, theme=None, parent=None):
        super().__init__(parent)
        self.proposal, self.app_context = proposal or {}, app_context
        self.setObjectName("BoardChangesBubble")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        empty = is_empty(self.proposal)
        self.label = with_icon(QLabel("No board changes were suggested for this answer." if empty else summary(self.proposal)),
                               "info" if empty else "ai")
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        self.button = None
        if not empty:
            self.button = QPushButton("Review")
            self.button.setToolTip("Read the suggestions and choose which ones to add. Nothing is on the board yet.")
            self.button.clicked.connect(self.review)
            layout.addWidget(self.button)
        self.update_theme(theme or {})

    def review(self) -> None:
        from gui.workspace.board_changes import open_review
        open_review(self.app_context, self.proposal)

    def update_theme(self, theme) -> None:
        theme = theme or {}
        self.label.setStyleSheet(f"color: {theme.get('text_main', '#fff')};")
        self.setStyleSheet(f"QFrame#BoardChangesBubble {{ background-color: {theme.get('bg_input', '#2b2b2b')}; "
                           f"border: 1px solid {theme.get('border', '#444')}; border-left: 4px solid "
                           f"{theme.get('accent', '#b366ff')}; border-radius: 6px; margin: 6px 0; }}")
