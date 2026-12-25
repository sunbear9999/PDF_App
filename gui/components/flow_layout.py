"""A layout that places items left to right and wraps them onto new lines when narrow.

Use it for rows of small controls (filter menus, chips) so a narrow dock gets two
short rows instead of one row wider than the dock.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget, QWidgetItem


class FlowLayout(QLayout):
    def __init__(self, parent: QWidget = None, spacing: int = 4) -> None:
        super().__init__(parent)
        self._items: List[QLayoutItem] = []
        self._stretch: Dict[int, int] = {}          # id(widget) -> share of the room left on its line
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def addWidget(self, widget: QWidget, stretch: int = 0) -> None:
        """As in ``QHBoxLayout``: with ``stretch`` the widget fills the room left on its line."""
        self.insertWidget(-1, widget, stretch)

    def addStretch(self, _stretch: int = 0) -> None:
        """Accepted so a ``QHBoxLayout`` row can become a wrapping one; a flow has no fixed gaps."""

    def insertWidget(self, index: int, widget: QWidget, stretch: int = 0) -> None:
        self.addChildWidget(widget)
        self._items.insert(index if index >= 0 else len(self._items), QWidgetItem(widget))
        if stretch:
            self._stretch[id(widget)] = stretch
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        if not 0 <= index < len(self._items):
            return None
        item = self._items.pop(index)
        self._stretch.pop(id(item.widget()), None)
        return item

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _lines(self, width: int) -> List[List[Tuple[QLayoutItem, QSize]]]:
        """Items grouped into lines no wider than ``width``."""
        lines, used = [], 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint().expandedTo(item.minimumSize())
            if size.width() > width > 0:                # too wide even alone on a line: shrink it
                size.setWidth(max(item.minimumSize().width(), width))
            if not lines or used + size.width() > width:
                lines.append([])
                used = 0
            lines[-1].append((item, size))
            used += size.width() + self.spacing()
        return lines

    def _share(self, line: List[Tuple[QLayoutItem, QSize]], width: int) -> None:
        shares = [self._stretch.get(id(item.widget()), 0) for item, _size in line]
        spare = width - sum(size.width() for _item, size in line) - self.spacing() * (len(line) - 1)
        if sum(shares) and spare > 0:
            for (item, size), share in zip(line, shares):
                size.setWidth(min(size.width() + spare * share // sum(shares), item.maximumSize().width()))

    def _arrange(self, rect: QRect, *, move: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        y = area.y()
        for number, line in enumerate(self._lines(area.width())):
            y += self.spacing() if number else 0
            height, x = max(size.height() for _item, size in line), area.x()
            self._share(line, area.width())
            for item, size in line:
                if move:                                # controls of different heights share a centre line
                    item.setGeometry(QRect(QPoint(x, y + (height - size.height()) // 2), size))
                x += size.width() + self.spacing()
            y += height
        return y - rect.y() + margins.bottom()


def flow_policy(widget: QWidget) -> None:
    """Let a widget holding a FlowLayout grow in height as its row wraps."""
    policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    widget.setSizePolicy(policy)
