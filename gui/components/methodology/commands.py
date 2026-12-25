"""Commands shared by the Brainstorm tab, chat messages and notices for the Methodology Library."""
from __future__ import annotations

from collections import deque
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QObject, Signal

from core.services.notifications import notify
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.utils.window_fit import fit_to_screen

SERVICE = "methodology_service"
OPEN_LIBRARY, TOGGLE_GROUNDING = "methodology.open_library", "methodology.toggle_grounding"


def service_of(app_context: Any) -> Any:
    return getattr(app_context, SERVICE, None)


def open_library(app_context: Any, parent=None, *, tab: str = "", profile_id: str = "", source_id: str = ""):
    """Open the Methodology Library window (one at a time)."""
    from gui.components.methodology.library_dialog import MethodologyLibraryDialog
    if service_of(app_context) is None:
        notify("The Methodology Library is not available. Restart Papyrus; if this stays, see the start-up notice.",
               "warning", key="methodology.unavailable")
        return None
    manager = getattr(app_context, "dialog_manager", None)
    if manager is None:
        dialog = MethodologyLibraryDialog(app_context, parent)
        fit_to_screen(dialog).show()
    else:
        dialog = manager.show(MethodologyLibraryDialog, key="methodology.library", singleton=True,
                              factory=lambda: MethodologyLibraryDialog(app_context, parent))
    if dialog is not None:
        dialog.show_place(tab, profile_id, source_id)
    return dialog


def install(app_context: Any, window: Any) -> None:
    """Notice buttons, the global shortcut, and start-up work. Qt thread, once per main window."""
    from core.services.methodology.tasks import OPEN_ACTION
    service, keys = service_of(app_context), getattr(app_context, "keybinding_registry", None)
    notices = getattr(app_context, "notification_service", None)
    if notices is not None:
        notices.register_action(OPEN_ACTION, lambda _payload: open_library(app_context, window), on_ui=True)
    if keys is not None:
        keys.bind(OPEN_LIBRARY, lambda *_: open_library(app_context, window), window)
    if service is not None:
        service.tasks.start_up()


class SourceOpener(QObject):
    """Open a citation, passage or document in the ordinary readers, and say how precise the location is."""

    def __init__(self, app_context: Any, report: Callable[[str], None], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        from gui.components.artifact_source_navigator import ArtifactSourceNavigator
        self._ctx, self._report = app_context, report
        self._navigator = ArtifactSourceNavigator(app_context, report, self)

    def open_card(self, card: Dict[str, Any]) -> None:
        if card.get("kind") == "methodology":
            service = service_of(self._ctx)
            if service is None:
                self._report("The Methodology Library is not available.")
                return
            self._navigator.navigate_with(lambda: service.citation_target(card))
            return
        viewer = getattr(self._ctx, "viewer", None)
        search = lambda: viewer.jump_to_source(card.get("title", ""), card.get("text", "")[:300])  # noqa: E731
        if card.get("artifact_id") and self._navigator.navigate(card["artifact_id"]):
            return
        if viewer is not None:
            search()

    def open_document(self, source_id: str) -> None:
        service = service_of(self._ctx)
        self._navigator.navigate_with(lambda: service.document_target(source_id))

    def shutdown(self) -> None:
        self._navigator.shutdown()


class EditQueue(QObject):
    """Run library changes one after another off the Qt thread. A later change never drops an earlier one."""

    done = Signal(str, object)        # action, result
    failed = Signal(str)

    def __init__(self, app_context: Any, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._waiting: deque = deque()
        self._action = ""
        self._runner = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self._runner.completed.connect(lambda _operation: self.done.emit(self._action, self._runner.result))
        self._runner.failed.connect(self.failed)
        self._runner.busy_changed.connect(lambda busy: None if busy else self._next())

    def submit(self, action: str, **arguments: Any) -> None:
        self._waiting.append((action, arguments))
        if not self._runner.busy:
            self._next()

    def _next(self) -> None:
        if self._waiting:
            self._action, arguments = self._waiting.popleft()
            self._runner.start("edit", action=self._action, arguments=arguments)

    def shutdown(self) -> None:
        self._runner.shutdown()


__all__ = ["SourceOpener", "EditQueue", "open_library", "install", "service_of", "SERVICE", "OPEN_LIBRARY",
           "TOGGLE_GROUNDING"]
