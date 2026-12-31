"""A small icon button that explains itself promptly."""
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QToolButton, QToolTip

HINT_MS = 300


class HintButton(QToolButton):
    """Says what it does soon after the pointer arrives.

    Qt's own tooltip waits until the pointer rests and is left out while another window is active.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hint_timer = QTimer(self)
        self.hint_timer.setSingleShot(True)
        self.hint_timer.setInterval(HINT_MS)
        self.hint_timer.timeout.connect(self._show_hint)

    def _show_hint(self):
        if self.isVisible():
            QToolTip.showText(self.mapToGlobal(QPoint(0, self.height())), self.toolTip(), self)

    def enterEvent(self, event):
        self.hint_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hint_timer.stop()
        QToolTip.hideText()
        super().leaveEvent(event)
