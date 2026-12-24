"""Compact, scrollable tabs for the Intelligence dock.

Each tab shows only its emoji (``IntelligenceViewSpec.icon``) and grows to
"emoji + name" while the pointer is over it, so a dozen views fit a narrow
dock. When they still do not fit, a horizontal scroll bar under the strip
scrolls them (the mouse wheel over the strip scrolls sideways too), instead of
Qt's small arrow buttons.

``IntelligenceTabs`` is a ``QTabWidget`` whose own bar is hidden and mirrored by
the strip, so callers keep the whole ``QTabWidget`` API (``tabText`` returns the
full name). Callers place ``tabs.strip_area`` above the tabs in their layout.
"""
from __future__ import annotations

from typing import Callable, List, Tuple

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QScrollArea, QTabBar, QTabWidget, QWidget

FALLBACK_ICON = "🧩"
SCROLLBAR_HEIGHT = 14          # thick enough to grab easily


class EmojiTabBar(QTabBar):
    """Tabs labelled by emoji; the hovered tab also shows its name."""
    hover_changed = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._names: List[Tuple[str, str]] = []       # (emoji, full name) per tab
        self._hovered = -1
        self.setMouseTracking(True)
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setDocumentMode(True)
        self.setDrawBase(False)
        self.setAccessibleName("Intelligence views")

    def insert_named(self, index: int, emoji: str, name: str) -> None:
        emoji = emoji or FALLBACK_ICON
        self._names.insert(index, (emoji, name))
        self.insertTab(index, emoji)
        self._describe(index)

    def remove_named(self, index: int) -> None:
        if 0 <= index < len(self._names):
            self._names.pop(index)
            if self._hovered == index:
                self._hovered = -1
            self.removeTab(index)

    def set_name(self, index: int, name: str) -> None:
        if 0 <= index < len(self._names):
            self._names[index] = (self._names[index][0], name)
            self._describe(index)

    def full_text(self, index: int) -> str:
        """Display text (labels arrive with ``&&`` for a literal ampersand, as QTabBar expects)."""
        emoji, name = self._names[index]
        return f"{emoji} {name}"

    def _describe(self, index: int) -> None:
        self.setTabText(index, self.full_text(index) if index == self._hovered else self._names[index][0])
        self.setAccessibleTabName(index, self._names[index][1].replace("&&", "&"))

    # ---------------------------------------------------------------- hover
    def mouseMoveEvent(self, event) -> None:
        self._hover(self.tabAt(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover(-1)
        super().leaveEvent(event)

    def _hover(self, index: int) -> None:
        if index == self._hovered:
            return
        previous, self._hovered = self._hovered, index
        for tab in (previous, index):
            if 0 <= tab < len(self._names):
                self._describe(tab)
        self.hover_changed.emit(index)


class TabStripArea(QScrollArea):
    """Holds the strip; scrolls it sideways with a visible bar and the mouse wheel."""

    def __init__(self, strip: EmojiTabBar, parent=None) -> None:
        super().__init__(parent)
        self.strip = strip
        self.setObjectName("intelligenceTabStrip")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.horizontalScrollBar().setFixedHeight(SCROLLBAR_HEIGHT)
        self.horizontalScrollBar().setAccessibleName("Scroll the Intelligence views")
        self.setWidget(strip)
        strip.hover_changed.connect(lambda *_: self.fit())
        strip.currentChanged.connect(self.show_current)

    def fit(self) -> None:
        """Size the strip to its tabs and this area to the strip (plus the bar when it is needed)."""
        self.strip.resize(self.strip.sizeHint())
        needs_bar = self.strip.width() > self.viewport().width() or self.strip.width() > self.width()
        self.setFixedHeight(self.strip.sizeHint().height() + (SCROLLBAR_HEIGHT if needs_bar else 0))

    def show_current(self, index: int) -> None:
        if index >= 0:
            rect = self.strip.tabRect(index)
            self.ensureVisible(rect.center().x(), rect.center().y(), rect.width() // 2 + 8, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta()
        step = delta.x() or delta.y()
        if step:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - step)
            event.accept()
            return
        super().wheelEvent(event)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())


class IntelligenceTabs(QTabWidget):
    """A ``QTabWidget`` shown through an ``EmojiTabBar`` in a scrolling ``TabStripArea``."""

    def __init__(self, icon_for: Callable[[QWidget], str], parent=None) -> None:
        super().__init__(parent)
        self._icon_for, self._syncing = icon_for, False
        self.tabBar().hide()
        self.strip = EmojiTabBar()
        self.strip_area = TabStripArea(self.strip)
        self.strip.currentChanged.connect(self._strip_selected)
        self.currentChanged.connect(self._sync_current)

    # Mirror every change of the hidden bar onto the strip.
    def tabInserted(self, index: int) -> None:
        super().tabInserted(index)
        self._syncing = True
        try:
            self.strip.insert_named(index, self._icon_for(self.widget(index)), self.tabBar().tabText(index))
            self.strip.setTabToolTip(index, self.tabBar().tabToolTip(index))
            self.strip.setCurrentIndex(self.currentIndex())
        finally:
            self._syncing = False
        self.strip_area.fit()

    def tabRemoved(self, index: int) -> None:
        super().tabRemoved(index)
        self._syncing = True
        try:
            self.strip.remove_named(index)
        finally:
            self._syncing = False
        self.strip_area.fit()

    def setTabText(self, index: int, text: str) -> None:
        super().setTabText(index, text)
        self.strip.set_name(index, text)
        self.strip_area.fit()

    def setTabToolTip(self, index: int, tip: str) -> None:
        super().setTabToolTip(index, tip)
        if 0 <= index < self.strip.count():
            name = self.tabText(index).replace("&&", "&")
            self.strip.setTabToolTip(index, f"{name}: {tip}" if tip else name)

    def setCurrentIndex(self, index: int) -> None:
        super().setCurrentIndex(index)
        self._sync_current(self.currentIndex())     # also when the caller blocked our signals

    def _sync_current(self, index: int) -> None:
        if self.strip.currentIndex() != index:
            self._syncing = True
            try:
                self.strip.setCurrentIndex(index)
            finally:
                self._syncing = False

    def _strip_selected(self, index: int) -> None:
        if not self._syncing and index != self.currentIndex():
            super().setCurrentIndex(index)
