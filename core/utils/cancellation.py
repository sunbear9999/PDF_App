"""Stopping long work promptly, including work that is waiting for a network that no longer answers.

A blocked read cannot be interrupted on Windows or Linux. ``read_ahead`` therefore does the
reading on a helper thread while the caller waits in short steps, so the caller can always stop.
``cancel_scope`` makes one check visible to everything called inside it on the same thread, which
lets install functions with older signatures (and plugins) be cancelled too. No Qt here.
"""
from __future__ import annotations

import queue
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterable, Iterator, Optional

POLL_SECONDS = 0.1
READ_AHEAD_ITEMS = 8

CancelCheck = Callable[[], bool]
_current: ContextVar[Optional[CancelCheck]] = ContextVar("papyrus_cancel_check", default=None)


class OperationCancelled(RuntimeError):
    """The user stopped this operation."""

    def __init__(self, message: str = "Cancelled") -> None:
        super().__init__(message)


class InstallerStillRunning(OperationCancelled):
    """Papyrus stopped waiting, but the installer cannot be stopped from here."""

    def __init__(self, name: str, pids) -> None:
        super().__init__(f"Papyrus stopped waiting, but {name} is still open. Finish or close it there.")
        self.pids = list(pids)


class TransferStalled(OSError):
    """Nothing arrived for longer than the allowed time."""


@contextmanager
def cancel_scope(check: CancelCheck):
    token = _current.set(check)
    try:
        yield
    finally:
        _current.reset(token)


def is_cancelled(check: Optional[CancelCheck] = None) -> bool:
    outer = _current.get()
    return bool((check is not None and check()) or (outer is not None and outer()))


def raise_if_cancelled(check: Optional[CancelCheck] = None) -> None:
    if is_cancelled(check):
        raise OperationCancelled()


def pause(seconds: float, check: Optional[CancelCheck] = None) -> None:
    """Sleep, but wake up and raise as soon as the operation is cancelled."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        raise_if_cancelled(check)
        time.sleep(min(POLL_SECONDS, max(0.0, end - time.monotonic())))
    raise_if_cancelled(check)


def read_ahead(open_source: Callable[[], Iterable[Any]], *, stall_seconds: float,
               cancelled: Optional[CancelCheck] = None) -> Iterator[Any]:
    """Yield what ``open_source()`` produces, read on a helper thread.

    Raises :class:`OperationCancelled` or :class:`TransferStalled` without waiting for the read
    to return. The helper closes the source itself, as soon as its own read ends."""
    items: queue.Queue = queue.Queue(READ_AHEAD_ITEMS)
    abandoned = threading.Event()

    def offer(kind: str, value: Any = None) -> bool:
        while not abandoned.is_set():
            try:
                items.put((kind, value), timeout=POLL_SECONDS)
                return True
            except queue.Full:
                continue
        return False

    def read() -> None:
        source = None
        try:
            source = open_source()
            for item in source:
                if not offer("item", item):
                    return
            offer("end")
        except BaseException as exc:            # handed to the caller, which decides what to do
            offer("error", exc)
        finally:
            close = getattr(source, "close", None)
            if close is not None:
                close()

    threading.Thread(target=read, daemon=True, name="papyrus-read-ahead").start()
    last = time.monotonic()
    try:
        while True:
            raise_if_cancelled(cancelled)
            try:
                kind, value = items.get(timeout=POLL_SECONDS)
            except queue.Empty:
                if time.monotonic() - last > stall_seconds:
                    raise TransferStalled("The connection stopped responding.") from None
                continue
            if kind == "end":
                return
            if kind == "error":
                raise value
            yield value
            last = time.monotonic()
    finally:
        abandoned.set()
