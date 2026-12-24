"""Off-Qt access to ``TodoService`` for the dock and every add point.

Reads are latest-wins (a newer read cancels an older one). Writes are **queued and run
one at a time**: ``ArtifactTaskRunner`` cancels a running task when a new one starts,
which would drop a write the user already made (two quick ticks), so writes never share
a runner with each other or with reads. A failed write is a toast, not a dialog.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from gui.components.artifact_tasks import ArtifactTaskRunner

SERVICE = "todo_service"
Callback = Optional[Callable[[Any], None]]


class TodoCommands(QObject):
    read_failed = Signal(str)

    def __init__(self, app_context, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.ctx = app_context
        self._reader = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self._writer = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self._read_callback: Callback = None
        self._queue: Deque[Tuple[str, Dict[str, Any], Callback]] = deque()
        self._current: Optional[Tuple[str, Dict[str, Any], Callback]] = None
        self._reader.completed.connect(self._read_done)
        self._reader.failed.connect(self.read_failed.emit)
        self._writer.completed.connect(self._write_done)
        self._writer.failed.connect(self._write_failed)
        self._writer.busy_changed.connect(self._writer_idle)

    @property
    def available(self) -> bool:
        return getattr(self.ctx, SERVICE, None) is not None

    def read(self, operation: str, callback: Callable[[Any], None], **arguments: Any) -> bool:
        self._read_callback = callback
        return self._reader.start(operation, **arguments)

    def write(self, operation: str, callback: Callback = None, **arguments: Any) -> bool:
        if not self.available:
            return False
        self._queue.append((operation, arguments, callback))
        self._next()
        return True

    @property
    def pending_writes(self) -> int:
        return len(self._queue) + (1 if self._current else 0)

    def shutdown(self) -> None:
        self._queue.clear()
        self._reader.shutdown()
        self._writer.shutdown()

    # ------------------------------------------------------------ plumbing
    def _next(self) -> None:
        if self._current is not None or not self._queue:
            return
        self._current = self._queue.popleft()
        operation, arguments, _callback = self._current
        if not self._writer.start(operation, **arguments):
            self._current = None
            self._queue.clear()                # no project: nothing queued can run

    def _read_done(self, _operation: str) -> None:
        callback, result = self._read_callback, self._reader.result
        if callback is not None:
            callback(result)

    def _write_done(self, _operation: str) -> None:
        current, self._current = self._current, None
        if current and current[2] is not None:
            current[2](self._writer.result)

    def _write_failed(self, error: str) -> None:
        self._current = None
        notify = getattr(getattr(self.ctx, "notification_service", None), "notify", None)
        if notify is not None:
            notify(str(error), "warning", key="todo.write_failed", cooldown=1)

    def _writer_idle(self, busy: bool) -> None:
        if not busy:
            self._current = None               # dropped by a project swap: move on
            self._next()


_shared: Dict[int, TodoCommands] = {}


def shared_commands(app_context) -> TodoCommands:
    """One app-wide queue for add points, so adds from different docks never race."""
    commands = _shared.get(id(app_context))
    if commands is None:
        from PySide6.QtWidgets import QApplication
        commands = TodoCommands(app_context, QApplication.instance())
        _shared[id(app_context)] = commands
    return commands
