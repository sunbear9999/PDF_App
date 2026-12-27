"""The one queue for everything Papyrus downloads and installs.

It belongs to the application, not to a window: closing Settings does not lose an installation
or its Cancel button. One job runs at a time, because two large downloads and a model check do
not fit in the memory of a small computer. A job that failed or was cancelled lets the next one
start. Public methods are called on the Qt thread; the work runs on a worker thread.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, Signal

from core.services._shared.qt_tasks import CallableWorker
from core.utils.cancellation import InstallerStillRunning, OperationCancelled, cancel_scope

MAX_LOG_LINES = 200
FINISHED_KEPT = 20
EXIT_WAIT_MS = 3000


class InstallState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCELLING = "cancelling"
    DONE = "done"
    CANCELLED = "cancelled"
    FAILED = "failed"


ACTIVE = frozenset({InstallState.QUEUED, InstallState.RUNNING, InstallState.CANCELLING})


@dataclass
class InstallJob:
    key: str                    # e.g. "dependency:language_id"
    label: str
    operation: Callable[["InstallReport"], Any]
    on_finished: Optional[Callable[["InstallJob"], None]] = None
    state: InstallState = InstallState.QUEUED
    message: str = ""
    percent: int = -1           # -1: not known
    error: str = ""
    log: List[str] = field(default_factory=list)
    stop: threading.Event = field(default_factory=threading.Event)

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def details(self) -> str:
        """Everything worth copying into a bug report."""
        return "\n".join(part for part in (self.label, self.error, *self.log) if part)


class InstallReport:
    """What a running job may tell the interface. Safe to use from the worker thread."""

    def __init__(self, job: InstallJob, notify: Callable[[], None]) -> None:
        self._job, self._notify = job, notify

    def progress(self, message: str, percent: int = -1) -> None:
        self._job.message, self._job.percent = str(message), max(-1, min(100, int(percent)))
        self._notify()

    def log(self, message: str) -> None:
        self._job.log.append(str(message))
        del self._job.log[:-MAX_LOG_LINES]

    def cancelled(self) -> bool:
        return self._job.stop.is_set()


class InstallManager(QObject):
    changed = Signal(str)       # job key: state, message or progress is different
    finished = Signal(str)      # job key: done, cancelled or failed
    _progressed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._jobs: Dict[str, InstallJob] = {}
        self._waiting: deque = deque()
        self._running: Optional[InstallJob] = None
        self._worker: Optional[CallableWorker] = None
        self._outcome: dict = {}
        self._external: Dict[str, list] = {}
        self._closing = False
        self._progressed.connect(self.changed, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------ requests

    def submit(self, key: str, label: str, operation: Callable[[InstallReport], Any],
               on_finished: Optional[Callable[[InstallJob], None]] = None) -> InstallJob:
        """Add a job. Asking twice for the same thing returns the job that is already there."""
        current = self._jobs.get(key)
        if current is not None and current.active:
            return current
        job = InstallJob(key, label, operation, on_finished)
        self._jobs.pop(key, None)
        self._jobs[key] = job
        self._forget_old()
        if self._still_open(key):
            self._finish(job, InstallState.FAILED, f"The earlier installer for {label} is still open. "
                                                   "Finish or close it, then try again.")
            return job
        self._waiting.append(job)
        self._start_next()
        self._describe_waiting()
        return job

    def cancel(self, key: str) -> None:
        job = self._jobs.get(key)
        if job is None or not job.active or job.state is InstallState.CANCELLING:
            return
        job.stop.set()
        if job is self._running:
            job.state, job.message, job.percent = InstallState.CANCELLING, "Cancelling…", -1
            self.changed.emit(key)
        else:
            self._waiting.remove(job)
            self._finish(job, InstallState.CANCELLED, "Cancelled")
            self._describe_waiting()

    def dismiss(self, key: str) -> None:
        """Forget a finished job, e.g. after its error was read."""
        if key in self._jobs and not self._jobs[key].active:
            del self._jobs[key]
            self.changed.emit(key)

    def shutdown(self) -> None:
        """Application exit: stop everything, and wait briefly so nothing is left half written."""
        self._closing = True
        for job in list(self._waiting):
            self.cancel(job.key)
        if self._running is not None:
            self.cancel(self._running.key)
        if self._worker is not None:
            self._worker.wait(EXIT_WAIT_MS)

    # ------------------------------------------------------------- queries

    def job(self, key: str) -> Optional[InstallJob]:
        return self._jobs.get(key)

    def jobs(self) -> List[InstallJob]:
        """Running first, then waiting in order, then finished with the newest first."""
        waiting = list(self._waiting)
        ended = [job for job in reversed(self._jobs.values()) if not job.active]
        return ([self._running] if self._running else []) + waiting + ended

    def busy(self) -> bool:
        return self._running is not None or bool(self._waiting)

    # -------------------------------------------------------------- running

    def _start_next(self) -> None:
        if self._running is not None or not self._waiting or self._closing:
            return
        job = self._running = self._waiting.popleft()
        job.state, job.message = InstallState.RUNNING, "Starting…"
        report = InstallReport(job, lambda: self._report(job))
        outcome: dict = {}

        def work() -> None:
            try:
                with cancel_scope(job.stop.is_set):
                    outcome.update(_as_result(job.operation(report)))
            except InstallerStillRunning as exc:
                outcome.update(ok=False, cancelled=True, error=str(exc), still_running=exc.pids)
            except OperationCancelled as exc:
                outcome.update(ok=False, cancelled=True, error=str(exc))
            except Exception as exc:
                outcome.update(ok=False, error=str(exc) or type(exc).__name__)

        self._worker = CallableWorker(work)          # no parent: see CallableWorker
        self._outcome = outcome
        self._worker.finished.connect(self._ended, Qt.ConnectionType.QueuedConnection)
        self._worker.start()
        self.changed.emit(job.key)

    def _report(self, job: InstallJob) -> None:
        if job.state is InstallState.CANCELLING:
            job.message, job.percent = "Cancelling: finishing the current step…", -1
        self._progressed.emit(job.key)

    def _ended(self) -> None:
        worker, job, outcome = self._worker, self._running, self._outcome
        if worker is None or job is None:
            return
        worker.wait()
        self._worker, self._running, self._outcome = None, None, {}
        self._remember_external(job.key, outcome.get("still_running") or [])
        if outcome.get("ok"):
            self._finish(job, InstallState.DONE, "")
        elif outcome.get("cancelled") or job.stop.is_set():
            self._finish(job, InstallState.CANCELLED, str(outcome.get("error") or "Cancelled"))
        else:
            self._finish(job, InstallState.FAILED, str(outcome.get("error") or "The installation failed."))
        self._start_next()
        self._describe_waiting()

    def _finish(self, job: InstallJob, state: InstallState, error: str) -> None:
        job.state, job.error, job.percent = state, error, 100 if state is InstallState.DONE else -1
        job.message = "Installed" if state is InstallState.DONE else error
        if job.on_finished is not None and not self._closing:
            try:
                job.on_finished(job)
            except Exception as exc:
                print(f"[Install] The step after {job.key} failed: {exc}")
        self.changed.emit(job.key)
        self.finished.emit(job.key)

    def _describe_waiting(self) -> None:
        for job in self._waiting:
            message = f"Waiting for {self._running.label}" if self._running else "Waiting"
            if job.message != message:
                job.message = message
                self.changed.emit(job.key)

    def _forget_old(self) -> None:
        ended = [key for key, job in self._jobs.items() if not job.active]
        for key in ended[:-FINISHED_KEPT]:
            del self._jobs[key]

    # ------------------------------------------- installers we cannot stop

    def _remember_external(self, key: str, pids: List[int]) -> None:
        import psutil
        found = []
        for pid in pids:
            try:
                found.append(psutil.Process(pid))
            except psutil.Error:
                continue
        self._external[key] = found

    def _still_open(self, key: str) -> bool:
        self._external[key] = [process for process in self._external.get(key, []) if process.is_running()]
        return bool(self._external[key])


def _as_result(value: Any) -> dict:
    return dict(value) if isinstance(value, dict) else {"ok": True}
