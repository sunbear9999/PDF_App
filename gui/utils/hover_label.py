"""The full name of a control, laid over the window while the pointer is on it.

Nothing is resized, so neighbours never move or get squeezed. A label near the right edge slides
left to stay inside the window.
"""
from __future__ import annotations

from typing import Optional, Tuple

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import isValid

from gui.icons import with_icon

EDGE_GAP = 4
COLORS = {"bg": "#268bd2", "fg": "#ffffff"}
_shown: Optional[Tuple[QWidget, QLabel]] = None        # (control, its label); one pointer, so one label


def set_theme(theme: dict) -> None:
    COLORS["bg"] = theme.get("accent_hover") or theme.get("accent") or COLORS["bg"]


def _pill(window: QWidget) -> QLabel:
    """One hover label per window, a child of it (never a stray top-level window)."""
    pill = getattr(window, "_toolbar_hover_pill", None)
    if pill is None:
        pill = QLabel(window)
        pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        pill.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        pill.setAccessibleName("Toolbar button name")
        pill.setTextFormat(Qt.TextFormat.PlainText)
        pill.hide()
        window._toolbar_hover_pill = pill
    pill.setStyleSheet(f"QLabel {{ background: {COLORS['bg']}; color: {COLORS['fg']}; border-radius: 4px; "
                       f"padding: 0px 8px 0px 7px; font-weight: bold; font-size: 14px; }}")
    return pill


def show_label(widget: QWidget, text: str, icon: str = "", area: Optional[QRect] = None,
               right: Optional[int] = None) -> QLabel:
    """Show ``text`` over ``widget`` (or over ``area`` of it, such as one tab), ending before ``right`` if given."""
    global _shown
    window, area = widget.window(), area or widget.rect()
    pill = _pill(window)
    pill.setWordWrap(False)
    with_icon(pill, icon, text, COLORS["fg"])
    _shown = (widget, pill)
    room = max(1, window.width() - 2 * EDGE_GAP)
    width, height = max(pill.sizeHint().width(), area.width()), area.height()
    if width > room:                                # longer than the window: use several lines
        pill.setWordWrap(True)
        width, height = room, max(height, pill.heightForWidth(room))
    corner = widget.mapTo(window, area.topLeft() if area else QPoint(0, 0))
    edge = window.width() - EDGE_GAP if right is None else widget.mapTo(window, QPoint(right, 0)).x()
    x = max(EDGE_GAP, min(corner.x(), edge - width))
    y = max(0, min(corner.y(), window.height() - height))
    pill.setGeometry(x, y, width, height)
    pill.raise_()
    pill.show()
    return pill


def is_showing(widget: QWidget) -> bool:
    return _shown is not None and _shown[0] is widget


def hide_other(widget: QWidget) -> None:
    """The pointer entered ``widget``: a label shown for anything else goes."""
    if _shown is not None and _shown[0] is not widget:
        hide_label(_shown[0])


def hide_label(widget: QWidget) -> None:
    """Remove the label if ``widget`` is showing it. Safe for a widget that is being deleted."""
    global _shown
    if _shown is None or _shown[0] is not widget:
        return
    pill, _shown = _shown[1], None
    if isValid(pill):
        pill.hide()
