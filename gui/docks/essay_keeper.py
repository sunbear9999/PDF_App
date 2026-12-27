"""Keeps the essay on screen saved, and shows the essays of the project that is open.

The editor is a web page that answers later, so nothing can be fetched from it while Papyrus is
closing. What was typed is therefore stored every two seconds, and at once with Save Project.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer

from core.events.domains.project_events import ProjectIntent

SAVE_MS = 2000


class EssayKeeper(QObject):
    def __init__(self, tab, bus) -> None:
        super().__init__(tab)
        self._tab = tab
        self._timer = QTimer(self)
        self._timer.setInterval(SAVE_MS)
        self._timer.timeout.connect(lambda: tab.save_essay_state(only_if_changed=True))
        self._timer.start()
        bus.project_action_requested.connect(self._requested)
        bus.project_loaded.connect(self._project_loaded)

    def _requested(self, intent, _payload=None) -> None:
        if intent == ProjectIntent.FLUSH_UI_STATES:
            self._tab.save_essay_state(only_if_changed=True)

    def _project_loaded(self, *_args) -> None:
        self._tab.show_project()


def keep_essays(tab, app_context) -> None:
    bus = getattr(app_context, "bus", None)
    if bus is not None:
        EssayKeeper(tab, bus)
