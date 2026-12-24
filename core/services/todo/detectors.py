"""Runs the “looks done” detectors when the project changes, off the Qt thread.

Listens to the event bus (sources added, citation records refreshed, the reader's page,
workspace connections, project loads) and to the intelligence scheduler's stage
outcomes. Every handler only queues work; one daemon worker runs it in order, under the
project lock, through ``TodoService`` (so changes are undoable and announced). A
detector that fails is logged and skipped: it must never break the action that fired it.

Bursts are coalesced: a batch import or a long scroll triggers one sweep, not hundreds.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from core.services.todo import detection

log = logging.getLogger(__name__)
SWEEP_DELAY_S = 3.0                # sources and citation records arrive in bursts
POSITION_EVENT = "READING_POSITION_CHANGED"


class TodoDetectors:
    def __init__(self, todo_service, bus=None, scheduler=None, *, start: bool = True) -> None:
        self.service = todo_service
        self.bus = bus
        self.scheduler = scheduler
        self._queue: "queue.Queue[Tuple[str, Callable, tuple]]" = queue.Queue()
        self._pending: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._connections = []
        self._thread: Optional[threading.Thread] = None
        self._stopped = False
        if start:
            self.start()

    # ---------------------------------------------------------------- wiring
    def start(self) -> None:
        bus = self.bus
        for name, slot in (("source_added", self._on_source_added), ("citation_table_data_ready", self._on_citations),
                           ("project_loaded", self._on_project), ("gui_action_requested", self._on_gui),
                           ("workspace_edge_added", self._on_edge)):
            signal = getattr(bus, name, None)
            if signal is not None:
                signal.connect(slot)
                self._connections.append((signal, slot))
        if self.scheduler is not None and hasattr(self.scheduler, "add_stage_listener"):
            self.scheduler.add_stage_listener(self._on_stage)
        self._thread = threading.Thread(target=self._run, name="todo-detectors", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped = True
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections = []
        if self.scheduler is not None and hasattr(self.scheduler, "remove_stage_listener"):
            self.scheduler.remove_stage_listener(self._on_stage)
        self._queue.put(("", lambda: None, ()))

    # ---------------------------------------------------------------- events
    def _on_source_added(self, *_args) -> None:
        self.submit_later("found_sources", detection.sweep_found_sources)

    def _on_citations(self, *_args) -> None:
        self.submit_later("found_sources", detection.sweep_found_sources)

    def _on_project(self, *_args) -> None:
        self.submit_later("found_sources", detection.sweep_found_sources)

    def _on_gui(self, event, payload) -> None:
        if getattr(event, "name", "") != POSITION_EVENT or not getattr(payload, "source_path", ""):
            return
        self.submit(f"range:{payload.source_path}", self._range, payload.source_path, int(payload.page or 0))

    def _on_edge(self, _event, payload) -> None:
        edge = getattr(payload, "edge_model", None)
        nodes = (getattr(edge, "source", ""), getattr(edge, "target", ""))
        if any(nodes):
            self.submit("", self._claims, nodes)

    def _on_stage(self, source_id, stage, status) -> None:
        if str(getattr(status, "value", status)) == detection.COMPLETE:
            self.submit("", self._stage, str(source_id or ""), str(stage or ""))

    # --------------------------------------------------------------- handlers
    def _range(self, service, path: str, page: int):
        if detection.has_open(service, "reading_range"):
            return detection.range_reached(service, page, path=path)
        return []

    def _claims(self, service, nodes):
        if detection.has_open(service, "claim"):
            return detection.claim_connected(service, nodes)
        return []

    def _stage(self, service, source_id: str, stage: str):
        if detection.has_open(service, "housekeeping"):
            return detection.stage_finished(service, source_id, stage, detection.COMPLETE)
        return None

    # ----------------------------------------------------------------- queue
    def submit(self, key: str, fn: Callable, *args: Any) -> None:
        """Queue ``fn(service, *args)``. A keyed job replaces a queued one with the same key."""
        if self._stopped:
            return
        if key:
            with self._lock:
                stamp = time.monotonic()
                self._pending[key] = stamp
            self._queue.put((key, fn, (stamp, *args)))
        else:
            self._queue.put(("", fn, args))

    def submit_later(self, key: str, fn: Callable, delay: float = SWEEP_DELAY_S) -> None:
        """Coalesce a burst: run ``fn`` once, ``delay`` seconds after the last request."""
        if self._stopped:
            return
        with self._lock:
            stamp = time.monotonic() + delay
            self._pending[key] = stamp
        timer = threading.Timer(delay, lambda: self._queue.put((key, fn, (stamp,))))
        timer.daemon = True
        timer.start()

    def drain(self, timeout: float = 5.0) -> None:
        """Tests: wait until everything queued so far has run."""
        done = threading.Event()
        self._queue.put(("", lambda _service: done.set(), ()))
        done.wait(timeout)

    def _run(self) -> None:
        while not self._stopped:
            key, fn, args = self._queue.get()
            if self._stopped:
                return
            if key:
                stamp, args = args[0], args[1:]
                with self._lock:
                    if self._pending.get(key) != stamp:
                        continue                    # a newer request for the same key is queued
                    self._pending.pop(key, None)
            self._call(fn, args)

    def _call(self, fn: Callable, args: tuple) -> None:
        service = self.service
        if getattr(getattr(service, "project_manager", None), "db_intelligence", None) is None:
            return                                   # no project open
        try:
            fn(service, *args)
        except Exception as exc:                     # a detector never breaks what fired it
            log.debug("To-do detector failed: %s", exc)


__all__ = ["TodoDetectors"]
