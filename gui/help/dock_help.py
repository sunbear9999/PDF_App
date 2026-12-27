"""A small help button in the title bar of each dock. F1 inside the dock opens the same page."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QObject, QSize
from PySide6.QtWidgets import QAbstractButton, QDockWidget, QToolButton

from core.events.domains.help_events import HelpIntent, HelpPayload
from gui.icons import with_icon

DOCK_TOPICS = {
    "research": "core.chat.overview", "slides": "core.slides.overview", "data_dock": "core.data.overview",
    "workspaces": "core.workspace.overview", "notes": "core.notes.overview", "intelligence": "core.intelligence.overview",
    "dicts": "core.dictionary.overview", "essays": "core.essay.overview", "citations": "core.citations.overview",
    "ocrs": "core.ocr.overview", "audios": "core.tts.overview", "scratchpads": "core.notes.scratchpads",
    "todo": "core.todo", "walkthrough": "core.help.research_walkthrough",
}
TOPIC_PROPERTY = "papyrus_help_topic"
_NATIVE = ("qt_dockwidget_floatbutton", "qt_dockwidget_closebutton")
_SIDE, _ICON, _GAP = 18, 14, 2
_MOVES = (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest)


class _TitleBarHelp(QObject):
    """Keeps the button left of Qt's own title bar buttons."""

    def __init__(self, dock: QDockWidget, app_context: Any, topic_id: str) -> None:
        super().__init__(dock)
        self._dock, self._ctx, self._topic = dock, app_context, topic_id
        self.button = with_icon(QToolButton(dock), "help")
        self.button.setObjectName("DockHelpButton")
        self.button.setAutoRaise(True)
        self.button.setIconSize(QSize(_ICON, _ICON))
        self.button.setFixedSize(_SIDE, _SIDE)
        self.button.setStyleSheet("QToolButton#DockHelpButton { border: none; padding: 0; }")
        self.button.setToolTip("Help with this panel (F1)")
        self.button.setAccessibleName("Help with this panel")
        self.button.clicked.connect(self._open)
        dock.installEventFilter(self)
        dock.topLevelChanged.connect(self._place)
        self._place()

    def eventFilter(self, _dock, event) -> bool:
        if event.type() in _MOVES:
            self._place()
        return False

    def _place(self, *_args) -> None:
        native = [button for button in (self._dock.findChild(QAbstractButton, name) for name in _NATIVE)
                  if button is not None and not button.isHidden()]
        first = min(native, key=lambda button: button.x(), default=None)
        has_title = first is not None and self._dock.titleBarWidget() is None
        self.button.setVisible(has_title)       # a floating dock may use the system's title bar: F1 remains
        if has_title:
            self.button.move(first.x() - _SIDE - _GAP, first.geometry().center().y() - _SIDE // 2)
            self.button.raise_()

    def _open(self) -> None:
        self._ctx.bus.help_action_requested.emit(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id=self._topic))


def attach_dock_help(dock: QDockWidget, dock_id: str, app_context: Any) -> None:
    topic_id = DOCK_TOPICS.get(dock_id, "")
    if topic_id and app_context is not None and dock.findChild(QToolButton, "DockHelpButton") is None:
        dock.setProperty(TOPIC_PROPERTY, topic_id)
        _TitleBarHelp(dock, app_context, topic_id)


def topic_of_dock(widget: Any) -> str:
    """The page of the dock that holds ``widget``, or ""."""
    while widget is not None:
        topic_id = widget.property(TOPIC_PROPERTY)
        if topic_id:
            return str(topic_id)
        widget = widget.parentWidget()
    return ""
