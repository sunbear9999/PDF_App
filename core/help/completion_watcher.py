"""
core/help/completion_watcher.py

Notices that the user did what a walkthrough step asks, by any of the ways the step accepts,
then emits ``done`` once. It only listens: it never clicks, types or changes anything.
Qt core only; disarmed on every step change.
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QEvent, QObject, QTimer, Signal

from core.help.input_filter import InputFilter
from core.help.step_watchers import TYPE_PAUSE_MS, is_activation
from core.help.walkthrough_events import EVENTS, matches
from core.help.walkthrough_models import DoneRoute, DoneWhen
from core.help.walkthrough_texts import changed

POLL_MS = 1000
RETRY_MS = 100               # until the first count, when the project was busy


class CompletionWatcher(QObject):
    done = Signal()

    def __init__(self, targets, bus, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._targets, self._bus = targets, bus
        self._wanted = DoneWhen()
        self._seen: set[DoneRoute] = set()
        self._listening: list = []
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._look)
        self._inputs: dict[DoneRoute, InputFilter] = {}
        self._start: dict[DoneRoute, Any] = {}  # the counts when the step came up
        self._typed: Optional[DoneRoute] = None
        self._pause = QTimer(self)              # typing counts once the user pauses
        self._pause.setSingleShot(True)
        self._pause.timeout.connect(lambda: self._typed is not None and self._met(self._typed))

    @property
    def armed(self) -> bool:
        return bool(self._wanted.routes)

    def arm(self, wanted: DoneWhen) -> None:
        self.disarm()
        self._wanted = wanted
        for route in wanted.routes:
            if route.kind == "event":
                self._listen(route)
            elif route.kind in ("click", "type"):
                self._inputs[route] = InputFilter(lambda event, r=route: self._on_input(r, event), self)
        if any(route.kind != "event" for route in wanted.routes):
            self._poll.start()
            self._look()

    def disarm(self) -> None:
        self._poll.stop()
        self._pause.stop()
        for heard in self._inputs.values():
            heard.clear()
            heard.deleteLater()
        for signal, slot in self._listening:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._listening, self._seen, self._wanted, self._start, self._inputs = [], set(), DoneWhen(), {}, {}

    # ------------------------------------------------------------------

    def _listen(self, route: DoneRoute) -> None:
        wanted = EVENTS.get(route.name)
        signal = getattr(self._bus, wanted.signal, None) if wanted is not None else None
        if signal is None:
            return

        def heard(*args) -> None:
            if matches(wanted, args):
                self._met(route)
        signal.connect(heard)
        self._listening.append((signal, heard))

    def _look(self) -> None:
        for route, heard in self._inputs.items():
            heard.watch(self._targets.resolve(route.name))      # its dock may have opened just now
        for route in self._wanted.routes:
            if route.kind == "condition" and route not in self._seen and self._targets.knows_condition(route.name) \
                    and self._targets.is_met(route.name):
                self._met(route)
            elif route.kind == "more" and route not in self._seen and self._has_grown(route):
                self._met(route)
            elif route.kind == "changed" and route not in self._seen and self._text_changed(route):
                self._met(route)
        # A project that is busy when the step comes up is asked again at once: what the user does
        # before the first count was taken would otherwise be missed.
        waiting = any(route.kind in ("more", "changed") and route not in self._start for route in self._wanted.routes)
        self._poll.setInterval(min(RETRY_MS, POLL_MS) if waiting else POLL_MS)

    def _has_grown(self, route: DoneRoute) -> bool:
        now, start = self._targets.count(route.name), self._start.get(route)
        if now is None:
            return False
        if start is None or start.scope != now.scope or now.number < start.number:
            self._start[route] = now            # first look, another project, or something was deleted
            return False
        return now.number > start.number

    def _text_changed(self, route: DoneRoute) -> bool:
        now, start = self._targets.count(route.name), self._start.get(route)
        if now is None:
            return False
        if start is None or start.scope != now.scope:
            self._start[route] = now
            return False
        return changed(start, now)

    def _on_input(self, route: DoneRoute, event) -> None:
        if route.kind == "click" and is_activation(event):
            # The control acts first, then the step counts as done.
            QTimer.singleShot(0, self, lambda: self._met(route))
        elif route.kind == "type" and event.type() == QEvent.Type.KeyRelease:
            self._typed = route
            self._pause.start(TYPE_PAUSE_MS)

    def _met(self, route: DoneRoute) -> None:
        if route not in self._wanted.routes:
            return                                          # the step changed meanwhile
        self._seen.add(route)
        if len(self._seen) == len(set(self._wanted.routes)) or not self._wanted.every:
            self.disarm()
            self.done.emit()
