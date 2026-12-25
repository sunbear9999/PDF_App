"""Tab bars that scroll sideways inside their own area, for more tabs than fit.

``TabStripArea`` holds any ``QTabBar`` and scrolls it (mouse wheel, optional scroll bar), so no Qt
arrow buttons sit on top of the tabs. ``MirroredTabs`` is a ``QTabWidget`` whose own bar is hidden and
copied to such a strip, so callers keep the whole ``QTabWidget`` API. ``SectionTabs`` adds a row under
the tabs with large Previous / Next buttons, shown only while the tabs do not all fit.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QTabBar, QTabWidget, QVBoxLayout, QWidget

from gui.icons import with_icon

SCROLLBAR_HEIGHT = 14          # thick enough to grab easily
ARROW_HEIGHT = 32


class TabStripArea(QScrollArea):
    """Holds a tab bar; scrolls it sideways with the mouse wheel and, if wanted, a visible bar."""

    def __init__(self, strip: QTabBar, parent=None, *, name: str = "tabs", scroll_bar: bool = True) -> None:
        super().__init__(parent)
        self.strip, self._scroll_bar = strip, scroll_bar
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if scroll_bar
                                          else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.horizontalScrollBar().setFixedHeight(SCROLLBAR_HEIGHT)
        self.horizontalScrollBar().setAccessibleName(f"Scroll the {name}")
        self.setWidget(strip)
        strip.currentChanged.connect(self.show_current)

    def overflows(self) -> bool:
        return self.strip.sizeHint().width() > self.width()

    def fit(self) -> None:
        """Size the strip to its tabs and this area to the strip (plus the bar when it is needed)."""
        self.strip.resize(self.strip.sizeHint())
        self.setFixedHeight(self.strip.sizeHint().height()
                            + (SCROLLBAR_HEIGHT if self._scroll_bar and self.overflows() else 0))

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


class MirroredTabs(QTabWidget):
    """A ``QTabWidget`` shown through ``strip``; place ``strip_area`` above it in the layout."""

    def __init__(self, strip: QTabBar, area: TabStripArea, parent=None) -> None:
        super().__init__(parent)
        self._syncing = False
        self.tabBar().hide()
        self.strip, self.strip_area = strip, area
        self.strip.currentChanged.connect(self._strip_selected)
        self.currentChanged.connect(self._sync_current)

    # What subclasses may show differently.
    def _strip_insert(self, index: int) -> None:
        self.strip.insertTab(index, self.tabIcon(index), self.tabText(index))

    def _strip_remove(self, index: int) -> None:
        self.strip.removeTab(index)

    def _strip_rename(self, index: int, text: str) -> None:
        self.strip.setTabText(index, text)

    # Mirror every change of the hidden bar onto the strip.
    def tabInserted(self, index: int) -> None:
        super().tabInserted(index)
        self._syncing = True
        try:
            self._strip_insert(index)
            self.strip.setTabToolTip(index, self.tabToolTip(index))
            self.strip.setCurrentIndex(self.currentIndex())
        finally:
            self._syncing = False
        self.strip_area.fit()

    def tabRemoved(self, index: int) -> None:
        super().tabRemoved(index)
        self._syncing = True
        try:
            self._strip_remove(index)
        finally:
            self._syncing = False
        self.strip_area.fit()

    def setTabText(self, index: int, text: str) -> None:
        super().setTabText(index, text)
        self._strip_rename(index, text)
        self.strip_area.fit()

    def setTabToolTip(self, index: int, tip: str) -> None:
        super().setTabToolTip(index, tip)
        self.strip.setTabToolTip(index, tip)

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


class _Header(QWidget):
    """The strip with the Previous / Next row under it."""

    def __init__(self, tabs: "SectionTabs") -> None:
        super().__init__()
        self.tabs = tabs
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(tabs.strip_area)
        self.row = QWidget(self)
        line = QHBoxLayout(self.row)
        line.setContentsMargins(8, 6, 8, 6)
        self.previous, self.next = QPushButton(self.row), QPushButton(self.row)
        self.next.setLayoutDirection(Qt.LayoutDirection.RightToLeft)       # its arrow points away from the name
        self.place = QLabel(self.row)
        for button, step in ((self.previous, -1), (self.next, 1)):
            button.setMinimumHeight(ARROW_HEIGHT)
            button.setIconSize(QSize(20, 20))
            button.setAutoDefault(False)
            button.clicked.connect(tabs.next_section if step > 0 else tabs.previous_section)
        for widget, stretch in ((self.previous, 0), (self.place, 1), (self.next, 0)):
            line.addWidget(widget, stretch)
        self.place.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.row)

    def refresh(self) -> None:
        tabs, index = self.tabs, self.tabs.currentIndex()
        self.row.setVisible(tabs.count() > 1 and tabs.strip_area.overflows())
        self.place.setText(f"{index + 1} of {tabs.count()}")
        for button, other, icon, word in ((self.previous, index - 1, "previous", "Previous"), (self.next, index + 1, "next", "Next")):
            exists = 0 <= other < tabs.count()
            name = tabs.tabText(other).replace("&&", "&") if exists else ""
            with_icon(button, icon, name.replace("&", "&&") or word)
            button.setAccessibleName(f"{word} section: {name}" if name else f"{word} section")
            button.setToolTip(f"{word} section")
            button.setEnabled(exists)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refresh()


class SectionTabs(MirroredTabs):
    """Tabs with a Previous / Next row; place ``header`` above this widget in the layout."""

    def __init__(self, parent=None, name: str = "sections") -> None:
        strip = QTabBar()
        strip.setUsesScrollButtons(False)
        strip.setExpanding(False)
        strip.setElideMode(Qt.TextElideMode.ElideNone)
        strip.setDrawBase(False)
        strip.setAccessibleName(name.capitalize())
        super().__init__(strip, TabStripArea(strip, name=name, scroll_bar=False), parent)
        self.header = _Header(self)
        self.currentChanged.connect(lambda _index: self.header.refresh())

    def tabInserted(self, index: int) -> None:
        super().tabInserted(index)
        self.header.refresh()

    def tabRemoved(self, index: int) -> None:
        super().tabRemoved(index)
        self.header.refresh()

    def previous_section(self) -> None:
        self.setCurrentIndex(max(0, self.currentIndex() - 1))

    def next_section(self) -> None:
        self.setCurrentIndex(min(self.count() - 1, self.currentIndex() + 1))


__all__ = ["MirroredTabs", "SectionTabs", "TabStripArea"]
