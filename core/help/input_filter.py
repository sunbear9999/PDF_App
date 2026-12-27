"""
core/help/input_filter.py

Hears clicks and keys on one control and everything inside it.

It never listens to the whole application: a Python filter there is called for every object in
Papyrus, also for those a web page is still building, and PySide then crashes. It happened when
the essay writer or the slides opened while a step waited for a click or for typing.
Qt core only (duck-typed widgets).
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject


class InputFilter(QObject):
    def __init__(self, heard: Callable[[Any], None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._heard = heard
        self._on: list = []

    def watch(self, target) -> None:
        """Again for the same target is fine: parts that were added since are included."""
        parts = _parts(target)
        if len(parts) == len(self._on) and all(new is old for new, old in zip(parts, self._on)):
            return
        self.clear()
        for part in parts:
            part.installEventFilter(self)
        self._on = parts

    def clear(self) -> None:
        for part in self._on:
            try:
                part.removeEventFilter(self)
            except RuntimeError:            # the control is gone
                pass
        self._on = []

    def eventFilter(self, _part, event) -> bool:
        self._heard(event)
        return False


def _parts(target) -> list:
    found, waiting = [], [target]
    while waiting:
        part = waiting.pop()
        try:
            if part is not None and part.isWidgetType():
                found.append(part)
                waiting.extend(part.children())
        except RuntimeError:
            pass
    return found
