"""Run library work (import, indexing, OCR) in the background, one job at a time.

Create this on the Qt thread; ``submit`` may be called from any thread. Each job is a tracked process-monitor entry with
progress and cancel. ``changed`` fires whenever library content may differ.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal

from core.services.methodology.files import Cancelled

Operation = Callable[..., Any]


class _Worker(QThread):
    advanced = Signal(str, int, int)

    def __init__(self, kind: str, label: str, operation: Operation) -> None:
        super().__init__()
        self.kind, self.label, self.operation = kind, label, operation
        self.job = None                       # set by ProcessRegistry
        self.result: Any = None
        self.error = ""
        self.was_cancelled = False

    def cancelled(self) -> bool:
        return self.isInterruptionRequested() or bool(self.job and self.job.abort_event.is_set())

    def run(self) -> None:
        try:
            self.result = self.operation(progress=self.advanced.emit, cancelled=self.cancelled)
        except Cancelled:
            self.was_cancelled = True
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class MethodologyJobs(QObject):
    changed = Signal()
    progress = Signal(str, str, int, int)          # kind, message, current, total
    succeeded = Signal(str, object)                # kind, result
    failed = Signal(str, str)                      # kind, message
    cancelled = Signal(str)
    busy_changed = Signal(bool)
    _requested = Signal(str, str, object)

    def __init__(self, process_registry: Any = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._registry = process_registry
        self._waiting: deque = deque()
        self._worker: Optional[_Worker] = None
        self._closing = False
        self._requested.connect(self._enqueue)       # queued when emitted by another thread

    @property
    def busy(self) -> bool:
        return self._worker is not None

    def submit(self, kind: str, label: str, operation: Operation) -> None:
        """Queue ``operation(progress=…, cancelled=…)``."""
        self._requested.emit(kind, label, operation)

    def _enqueue(self, kind: str, label: str, operation: Operation) -> None:
        if self._closing:
            return
        self._waiting.append(_Worker(kind, label, operation))
        if self._worker is None:
            self._next()

    def cancel(self) -> None:
        """Stop the running job and forget the queued ones."""
        self._waiting.clear()
        if self._worker is not None:
            self._worker.requestInterruption()

    def shutdown(self, wait_ms: int = 5000) -> None:
        self._closing = True
        worker = self._worker
        self.cancel()
        if worker is not None and worker.isRunning():
            worker.wait(wait_ms)

    def _next(self) -> None:
        if not self._waiting:
            self.busy_changed.emit(False)
            return
        worker = self._worker = self._waiting.popleft()
        worker.advanced.connect(self._advanced, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.busy_changed.emit(True)
        if self._registry is not None:
            self._registry.enqueue_runner(worker, worker.label, job_type="Methodology", is_express=True,
                                          metadata={"can_cancel": True, "is_background": True})
        else:
            worker.start()

    def _advanced(self, message: str, current: int, total: int) -> None:
        worker = self._worker
        if worker is None:
            return
        self.progress.emit(worker.kind, message, current, total)
        if self._registry is not None and worker.job is not None:
            self._registry.update_job_progress(worker.job.id, current, total, message)

    def _finished(self) -> None:
        worker, self._worker = self._worker, None
        if worker is None:
            return
        if self._registry is not None and worker.job is not None:
            self._registry.complete_job(worker.job.id)
        if not self._closing:
            if worker.error:
                self.failed.emit(worker.kind, worker.error)
            elif worker.was_cancelled:
                self.cancelled.emit(worker.kind)
            else:
                self.succeeded.emit(worker.kind, worker.result)
            self.changed.emit()
        worker.deleteLater()
        self._next()


__all__ = ["MethodologyJobs"]
