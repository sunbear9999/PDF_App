"""Compact, scrollable tabs for the Intelligence dock.

Each tab shows only its icon (``IntelligenceViewSpec.icon``), so a dozen views fit a narrow dock.
Pointing at one lays its icon and name over the window (``hover_label``): no tab changes size, and
near the right edge the name slides left, so the last tab is as readable as the first. When the
icons do not fit, a horizontal scroll bar (or the mouse wheel) scrolls them.

Callers place ``tabs.strip_area`` above the tabs in their layout; ``tabText`` returns the full name.
"""
from __future__ import annotations

from typing import Callable, List, Tuple

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QTabBar, QWidget

from gui.components.tab_strip import MirroredTabs, TabStripArea
from gui.icons import icon, resolve
from gui.utils.hover_label import hide_label, show_label

FALLBACK_ICON = "puzzle"


class IconTabBar(QTabBar):
    """Tabs labelled by icon; the hovered tab's name is laid over the window."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._names: List[Tuple[str, str]] = []       # (icon, full name) per tab
        self._hovered = -1
        self.setMouseTracking(True)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setDocumentMode(True)
        self.setDrawBase(False)
        self.setAccessibleName("Intelligence views")

    def insert_named(self, index: int, icon_name: str, name: str) -> None:
        icon_name = resolve(icon_name) or FALLBACK_ICON
        self._names.insert(index, (icon_name, name))
        self.insertTab(index, icon(icon_name, self), "")
        self.set_name(index, name)

    def remove_named(self, index: int) -> None:
        if 0 <= index < len(self._names):
            self._hover(-1)
            self._names.pop(index)
            self.removeTab(index)

    def set_name(self, index: int, name: str) -> None:
        if 0 <= index < len(self._names):
            self._names[index] = (self._names[index][0], name)
            self.setAccessibleTabName(index, name.replace("&&", "&"))

    # ---------------------------------------------------------------- hover
    def mouseMoveEvent(self, event) -> None:
        self._hover(self.tabAt(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def event(self, event) -> bool:
        if event.type() in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.Wheel, QEvent.Type.MouseButtonPress):
            self._hover(-1)
        return super().event(event)

    def _hover(self, index: int) -> None:
        if index == self._hovered:
            return
        self._hovered = index
        hide_label(self)
        if 0 <= index < len(self._names):
            name, text = self._names[index]
            show_label(self, text.replace("&&", "&"), name,
                       area=self.tabRect(index).intersected(self.visibleRegion().boundingRect()))


class IntelligenceTabs(MirroredTabs):
    """A ``QTabWidget`` shown through an ``IconTabBar`` in a scrolling ``TabStripArea``."""

    def __init__(self, icon_for: Callable[[QWidget], str], parent=None) -> None:
        strip = IconTabBar()
        super().__init__(strip, TabStripArea(strip, name="Intelligence views"), parent)
        self.strip_area.setObjectName("intelligenceTabStrip")
        self._icon_for = icon_for

    def _strip_insert(self, index: int) -> None:
        self.strip.insert_named(index, self._icon_for(self.widget(index)), self.tabText(index))

    def _strip_remove(self, index: int) -> None:
        self.strip.remove_named(index)

    def _strip_rename(self, index: int, text: str) -> None:
        self.strip.set_name(index, text)

    def setTabToolTip(self, index: int, tip: str) -> None:
        super().setTabToolTip(index, tip)
        if 0 <= index < self.strip.count():
            name = self.tabText(index).replace("&&", "&")
            self.strip.setTabToolTip(index, f"{name}: {tip}" if tip else name)
