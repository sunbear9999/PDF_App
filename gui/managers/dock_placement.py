"""
gui/managers/dock_placement.py

Where a newly opened dock goes.

Assumed layout (users may rearrange; this only decides where *new* docks land):
the Document Explorer on the far left (≈1/8 of the width), one dock group on the
left half of the rest and one on the right half (≈3/8 each). A new dock opens on
the side opposite the dock the user was last working in, as a tab of the dock
already there, or beside the active dock when that side is empty. So with the
walkthrough on the left and the Source Viewer on the right, opening the Research
Assistant puts it in a tab next to the Source Viewer.
"""
from __future__ import annotations

import weakref
from collections import deque
from typing import List, Optional

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDockWidget

EXPLORER = "DocExplorerDock"
EXPLORER_SHARE = 1 / 8
SIDE_SHARE = 3 / 8
LEFT, RIGHT = "left", "right"
HISTORY = 6          # recent docks; the newest that is still open (and not the new one) counts as active


def on_screen(dock: QDockWidget) -> bool:
    """Docked and actually showing: a tab hidden behind another reports visible with stale geometry."""
    return dock.isVisible() and not dock.isFloating() and not dock.visibleRegion().isEmpty()


def dock_of(widget) -> Optional[QDockWidget]:
    while widget is not None:
        if isinstance(widget, QDockWidget):
            return widget
        widget = widget.parentWidget()
    return None


class DockPlacement:
    def __init__(self, window) -> None:
        self.window = window
        self._recent = deque(maxlen=HISTORY)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus_changed)

    # ------------------------------------------------------------ tracking

    def _on_focus_changed(self, _old, new) -> None:
        dock = dock_of(new)
        if dock is not None and dock.objectName() != EXPLORER and dock.window() is self.window:
            self.note_active(dock)

    def note_active(self, dock: QDockWidget) -> None:
        self._recent = deque((ref for ref in self._recent if ref() is not dock), maxlen=HISTORY)
        self._recent.append(weakref.ref(dock))

    def active_dock(self, exclude: Optional[QDockWidget] = None) -> Optional[QDockWidget]:
        """The dock the user last worked in, ignoring ``exclude`` (the dock being placed: it may
        already have taken focus) and docks since closed, hidden or floated."""
        for ref in reversed(self._recent):
            dock = ref()
            if (dock is not None and dock is not exclude and shiboken6.isValid(dock)
                    and dock.isVisible() and not dock.isFloating()):
                return dock
        return None

    # ------------------------------------------------------------ placing

    def place(self, dock: QDockWidget, area: Qt.DockWidgetArea) -> None:
        window = self.window
        if window.dockWidgetArea(dock) == Qt.DockWidgetArea.NoDockWidgetArea:
            window.addDockWidget(area, dock)
        active = self.active_dock(exclude=dock)
        target = RIGHT if active is None or self.side_of(active) == LEFT else LEFT
        group = [d for d in self._docked(exclude=dock) if self.side_of(d) == target]
        if group:
            anchor = max(group, key=lambda d: d.width() * d.height())
            window.tabifyDockWidget(anchor, dock)
        elif active is not None:
            self._beside(active, dock, target)
        else:
            self._beside_default(dock)
        dock.show()
        dock.raise_()
        self.note_active(dock)

    def side_of(self, dock: QDockWidget) -> str:
        centre = dock.mapTo(self.window, dock.rect().center()).x()
        return LEFT if centre < self.window.width() / 2 else RIGHT

    def _docked(self, exclude: Optional[QDockWidget] = None) -> List[QDockWidget]:
        return [d for d in self.window.findChildren(QDockWidget)
                if d is not exclude and shiboken6.isValid(d) and on_screen(d) and d.objectName() != EXPLORER]

    def _beside(self, active: QDockWidget, dock: QDockWidget, target: str) -> None:
        window = self.window
        explorer = self._explorer()
        if target == RIGHT:
            window.splitDockWidget(active, dock, Qt.Orientation.Horizontal)
            self._resize([active, dock])
        elif explorer is not None:
            window.splitDockWidget(explorer, dock, Qt.Orientation.Horizontal)   # between explorer and active
            self._resize([dock, active])
        else:
            window.splitDockWidget(dock, active, Qt.Orientation.Horizontal)     # active moves right of dock
            self._resize([dock, active])

    def _beside_default(self, dock: QDockWidget) -> None:
        anchor = getattr(self.window, "pdf_dock", None)
        if anchor is not None and shiboken6.isValid(anchor) and anchor is not dock and anchor.isVisible():
            self.window.splitDockWidget(anchor, dock, Qt.Orientation.Horizontal)
            self._resize([anchor, dock])

    def _explorer(self) -> Optional[QDockWidget]:
        for d in self.window.findChildren(QDockWidget):
            if d.objectName() == EXPLORER and shiboken6.isValid(d) and d.isVisible() and not d.isFloating():
                return d
        return None

    def _resize(self, pair: List[QDockWidget]) -> None:
        width = self.window.width()
        docks, sizes = list(pair), [int(width * SIDE_SHARE)] * len(pair)
        explorer = self._explorer()
        if explorer is not None:
            docks.insert(0, explorer)
            sizes.insert(0, int(width * EXPLORER_SHARE))
        try:
            self.window.resizeDocks(docks, sizes, Qt.Orientation.Horizontal)
        except Exception:
            pass
