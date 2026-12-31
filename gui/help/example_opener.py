"""Opening the example project brings its guided tutorial with it, however the project was opened."""
from __future__ import annotations

from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QTimer

from core.help.walkthrough_models import EXAMPLE_PROJECT

SETTLE_MS = 400         # a project that opens at startup puts the saved panels back first


class ExampleTutorialOpener(QObject):
    """``show`` gets the id of the part to go on with. Loading the same copy again changes nothing."""

    def __init__(self, app_context: Any, show: Callable[[str], None], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._example = getattr(app_context, "example_project_service", None)
        self._help, self._show, self._seen = app_context.help_service, show, None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SETTLE_MS)
        self._timer.timeout.connect(self._open)
        if self._example is not None:
            self._example.changed.connect(self._changed)
            self._changed()

    def _changed(self) -> None:
        copy = self._example.open_copy()
        if copy != self._seen:
            self._seen = copy
            self._timer.start() if copy is not None else self._timer.stop()

    def forget(self) -> None:
        """The user has just chosen a walkthrough: leave it on screen."""
        self._timer.stop()

    def _open(self) -> None:
        part = self.part() if self._example.is_open() else ""
        if part:
            self._show(part)

    def part(self) -> str:
        """Where the user is in this copy: the part last on screen, else the first one not finished."""
        store = self._help.progress_store
        parts = [spec for spec in self._help.walkthroughs.listed() if spec.context == EXAMPLE_PROJECT]
        progress = {spec.id: store.place_for(spec).load_walkthrough(spec) for spec in parts}
        left = [key for key, place in progress.items() if not place.completed]
        last = store.last_walkthrough()
        if last in left and progress[last].step_id:
            return last
        return left[0] if left else ""

    def shutdown(self) -> None:
        self._timer.stop()
        if self._example is not None:
            self._example.changed.disconnect(self._changed)
            self._example = None
