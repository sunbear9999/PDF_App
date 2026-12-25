"""Keep docks and dialogs usable on small and scaled screens.

A 1920x1080 screen at 200% has 960x540 logical pixels, less the taskbar. Nothing here scales
content or shrinks fonts: what does not fit can be scrolled, and a dialog's buttons stay visible.
"""
from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QAbstractButton, QBoxLayout, QDialog, QDialogButtonBox, QDockWidget, QFrame, QLabel,
                               QLayoutItem, QMessageBox, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from gui.utils.button_fit import keep_buttons_whole

FRAME = QSize(16, 48)                 # title bar and borders, which Qt's sizes leave out
SMALLEST_DOCK = QSize(200, 120)
FITTED = "papyrus_fitted"
OWN_SCROLLING = ("workspaces",)       # the board is a scrolling view itself


def secondary_window_flags(resizable: bool = True) -> Qt.WindowType:
    """Window type of dialogs.

    Linux: ``Tool`` keeps them out of the taskbar and stops the desktop panel from appearing over
    a full-screen Papyrus. Windows: a normal dialog; ``Tool`` there means a tiny title bar and no
    maximise button, and an owned dialog has no taskbar entry anyway.
    """
    windows = sys.platform == "win32"
    flags = (Qt.WindowType.Dialog if windows else Qt.WindowType.Tool) | Qt.WindowType.WindowTitleHint \
        | Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowCloseButtonHint
    return flags | Qt.WindowType.WindowMaximizeButtonHint if resizable and windows else flags


class FitScrollArea(QScrollArea):
    """Shows its content at full size when there is room, and scrolls it when there is not."""

    def __init__(self, content: QWidget, parent: Optional[QWidget] = None, smallest: QSize = SMALLEST_DOCK) -> None:
        super().__init__(parent)
        self._smallest = smallest
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setObjectName("papyrusFitArea")
        content.setObjectName(content.objectName() or "papyrusFitContent")
        self.setStyleSheet("QScrollArea#papyrusFitArea, QWidget#papyrusFitContent { background: transparent; border: none; }")
        self.setWidget(content)

    def minimumSizeHint(self) -> QSize:
        return self.widget().minimumSizeHint().boundedTo(self._smallest)

    def sizeHint(self) -> QSize:
        return self.widget().sizeHint()


class CurrentPageStack(QStackedWidget):
    """A stack as small as its visible page; Qt's own counts every hidden page as well."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.currentChanged.connect(lambda _index: self.updateGeometry())

    def minimumSizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.minimumSizeHint().expandedTo(page.minimumSize()) if page is not None else QSize()

    def sizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.sizeHint() if page is not None else QSize()


def scroll_contents(widget: QWidget) -> Optional[FitScrollArea]:
    """Move ``widget``'s contents into a scroll area inside it. Callers keep the same ``widget``."""
    layout = QWidget.layout(widget)
    if layout is None or widget.property(FITTED):
        return None
    widget.setProperty(FITTED, True)
    content = QWidget()
    content.setLayout(layout)                       # Qt moves the child widgets along with it
    content.setMinimumSize(widget.minimumSize())
    widget.setMinimumSize(0, 0)
    area = FitScrollArea(content, widget)
    outer = QVBoxLayout(widget)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    outer.addWidget(area)
    return area


def fit_dock(dock: QDockWidget, dock_id: str = "") -> None:
    """Let a dock become small: its contents scroll instead of holding the main window open."""
    dock.setMinimumSize(SMALLEST_DOCK)
    keep_buttons_whole(dock)
    inner = dock.widget()
    if inner is None or dock_id in OWN_SCROLLING or isinstance(inner, (QScrollArea, QLabel)):
        return
    scroll_contents(inner)


def available_size(widget: QWidget) -> QSize:
    """Room for a dialog's content on the screen it opens on."""
    parent = widget.parentWidget()
    screen = (parent.window() if parent is not None else widget).screen()
    return screen.availableGeometry().size() - FRAME


def fit_to_screen(dialog: QDialog, limit: Optional[QSize] = None) -> QDialog:
    """Cap ``dialog`` to the screen; when its contents need more, they scroll above its buttons."""
    if isinstance(dialog, QMessageBox) or not isinstance(dialog, QWidget):
        return dialog
    keep_buttons_whole(dialog)
    limit = limit or available_size(dialog)
    layout = QWidget.layout(dialog)
    needs = layout.totalMinimumSize() if layout is not None else QSize()
    if layout is not None and (needs.width() > limit.width() or needs.height() > limit.height()):
        _scroll_above_buttons(dialog)
    if not dialog.minimumSize().boundedTo(limit) == dialog.minimumSize():
        dialog.setMinimumSize(dialog.minimumSize().boundedTo(limit))
    wanted = dialog.size() if dialog.testAttribute(Qt.WidgetAttribute.WA_Resized) else dialog.sizeHint()
    if wanted.width() > limit.width() or wanted.height() > limit.height():
        dialog.resize(wanted.boundedTo(limit))
    return dialog


def _scroll_above_buttons(dialog: QDialog) -> None:
    if dialog.property(FITTED):
        return
    layout = QWidget.layout(dialog)
    buttons = None
    if isinstance(layout, QBoxLayout) and layout.count() > 1 and _is_button_row(layout.itemAt(layout.count() - 1)):
        buttons = layout.takeAt(layout.count() - 1)
    margins = layout.contentsMargins()
    scroll_contents(dialog)
    if buttons is None:
        return
    outer = QWidget.layout(dialog)
    if buttons.widget() is not None:
        outer.addWidget(buttons.widget())
    else:
        row = buttons.layout()
        row.setContentsMargins(margins.left(), 6, margins.right(), margins.bottom())
        outer.addLayout(row)


def _is_button_row(item: QLayoutItem) -> bool:
    if item.widget() is not None:
        return isinstance(item.widget(), (QDialogButtonBox, QAbstractButton))
    row = item.layout()
    if row is None:
        return False
    widgets = [row.itemAt(i).widget() for i in range(row.count()) if row.itemAt(i).spacerItem() is None]
    return bool(widgets) and all(isinstance(w, (QAbstractButton, QDialogButtonBox, QLabel)) for w in widgets) \
        and any(not isinstance(w, QLabel) for w in widgets)
