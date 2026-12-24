"""Workspace toolbar: same-size emoji buttons whose name appears on hover, and frame sizing.

Same rule as the Intelligence dock tabs (``gui/docks/intelligence_tab_strip.py``): each
tool shows only its emoji, and the button under the pointer (or reached with Tab) shows
"emoji + name". The name is drawn as a label laid over the window starting at the
button, not by resizing the button, so neighbours never get squeezed or cropped and a
label near the right edge slides left to stay inside the window. The tooltip carries a
description of what the tool does (``DESCRIPTIONS``), not just its name.

``fit(view)`` sizes the floating toolbar frame to its content, capped at the canvas
width; the second row is a ``FlowLayout`` that wraps instead of overflowing.
"""
from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

KEEP_FULL_PROPERTY = "workspace_toolbar_full"   # set True on a button that must keep its label
BUTTON_W, BUTTON_H = 32, 28
FRAME_MARGIN = 15                               # the frame floats this far from the canvas corner
EDGE_GAP = 4
BUTTON_STYLE = ("QPushButton { padding: 0px; border-radius: 4px; font-size: 14px; }"
                "QPushButton:checked { border: 2px solid palette(highlighted-text); }")
_PILL_STYLE = {"bg": "#268bd2", "fg": "#ffffff"}

# attribute on the view -> (name shown on hover, what the tooltip explains)
DESCRIPTIONS: Dict[str, tuple] = {
    "btn_add_workspace": ("New board", "Create a new board: a separate canvas in this project for another topic, "
                                       "section or draft. Switch boards with the list on the left."),
    "btn_ai_tools": ("Generative AI tools", "Tools that use a local generative model: Draft Outline, Find Weakpoints "
                                            "and Suggest Groups. Every result is shown for you to check first."),
    "btn_add_main_idea": ("New card", "Add an empty card in the middle of the view; pick its type and type its text."),
    "btn_undo": ("Undo", "Undo the last change to this board."),
    "btn_redo": ("Redo", "Redo the change you just undid."),
    "btn_recenter": ("Fit board", "Zoom and scroll so every card on the board is in view."),
    "btn_find_evidence": ("Find evidence", "Select a claim or question, then list passages from your project that may "
                                           "support, undercut or answer it (search + reranker, no generation)."),
    "btn_toggle_row2": ("More tools", "Show or hide the second row: filters, colours, tidy, export, Inbox, sources, "
                                      "Connect, Health, Plan and ghost links."),
    "btn_color_pdf": ("Colour by source", "Colour every card by the document it came from, so sources stand apart."),
    "btn_declutter": ("Tidy", "Move overlapping cards apart. Undo puts them back."),
    "btn_export": ("Export image", "Save a picture of the current board."),
    "btn_unused_highlights": ("Inbox", "Notes, entities and discoveries from your project that are not on this board "
                                       "yet; add them one by one or all at once."),
    "btn_add_source": ("Add source", "Put a project source on the board, or import an image (PNG/JPG) as a Chart "
                                     "card. You can also drop images onto the board."),
    "btn_connect_tool": ("Connect", "Connect tool: drag from one card to another to connect them. Esc cancels."),
    "btn_board_health": ("Board health", "List weak spots found by counting, no AI: claims with one or no source, "
                                         "unanswered critiques, open gaps, loose quotes."),
    "btn_start_plan": ("Research plan", "Start a research plan in the To-do list: steps with sub-steps and Show me."),
}


def split_label(text: str):
    """``"🎯 Center"`` -> ``("🎯", "Center")``; a bare emoji -> ``(text, "")``."""
    text = (text or "").strip()
    head, _, rest = text.partition(" ")
    if not rest or head.isalnum():
        return text, ""
    return head, rest.strip()


def set_theme(theme: dict) -> None:
    _PILL_STYLE["bg"] = theme.get("accent_hover") or theme.get("accent") or _PILL_STYLE["bg"]


def _pill(window: QWidget) -> QLabel:
    """One hover label per window, a child of it (never a stray top-level window)."""
    pill = getattr(window, "_toolbar_hover_pill", None)
    if pill is None:
        pill = QLabel(window)
        pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        pill.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        pill.setAccessibleName("Toolbar button name")
        pill.hide()
        window._toolbar_hover_pill = pill
    pill.setStyleSheet(f"QLabel {{ background: {_PILL_STYLE['bg']}; color: {_PILL_STYLE['fg']}; border-radius: 4px; "
                       f"padding: 0px 8px 0px 7px; font-weight: bold; font-size: 14px; }}")
    return pill


class _HoverExpand(QObject):
    """Shows "emoji name" over the button while it is hovered or reached with Tab."""

    def __init__(self, button: QPushButton, emoji: str, name: str):
        super().__init__(button)
        self.button, self.emoji, self.name = button, emoji, name
        button.installEventFilter(self)

    def full_text(self) -> str:
        return f"{self.emoji} {self.name}"

    def show(self) -> QLabel:
        window = self.button.window()
        pill = _pill(window)
        pill.setText(self.full_text())
        pill.adjustSize()
        width, height = max(pill.sizeHint().width(), self.button.width()), self.button.height()
        corner = self.button.mapTo(window, QPoint(0, 0))
        x = min(corner.x(), max(EDGE_GAP, window.width() - width - EDGE_GAP))
        pill.setGeometry(x, corner.y(), width, height)
        pill.raise_()
        pill.show()
        return pill

    def hide(self) -> None:
        pill = getattr(self.button.window(), "_toolbar_hover_pill", None)
        if pill is not None and pill.text() == self.full_text():
            pill.hide()

    def eventFilter(self, obj, event):
        kind = event.type()
        tabbed = kind == QEvent.Type.FocusIn and event.reason() in (Qt.FocusReason.TabFocusReason,
                                                                     Qt.FocusReason.BacktabFocusReason)
        if kind == QEvent.Type.Enter or tabbed:
            self.show()
        elif kind in (QEvent.Type.Leave, QEvent.Type.FocusOut, QEvent.Type.Hide, QEvent.Type.MouseButtonPress):
            self.hide()
        return False


def compact(button: QPushButton, name: Optional[str] = None, description: str = "") -> Optional[_HoverExpand]:
    """Make ``button`` a same-size emoji button with a hover name; returns the controller (or None)."""
    if getattr(button, "_hover_expand", None) is not None or button.property(KEEP_FULL_PROPERTY):
        return getattr(button, "_hover_expand", None)
    emoji, label = split_label(button.text())
    label = name or label
    if not label:
        return None
    detail = description or (button.toolTip() if label.lower() not in button.toolTip().lower() else "")
    button.setToolTip(f"<b>{label}</b><br>{detail}" if detail else label)
    button.setAccessibleName(label)
    button.setText(emoji)
    button.setMinimumSize(0, 0)
    button.setMaximumSize(16777215, 16777215)
    button.setFixedSize(BUTTON_W, BUTTON_H)
    button.setStyleSheet(BUTTON_STYLE)
    controller = _HoverExpand(button, emoji, label)
    button._hover_expand = controller
    return controller


def set_emoji(button: QPushButton, emoji: str) -> None:
    """Change the emoji of a compact button (e.g. a toggle) without losing its name."""
    controller = getattr(button, "_hover_expand", None)
    button.setText(emoji)
    if controller is not None:
        controller.emoji = emoji


def compact_row(row: QWidget, names: Optional[Dict[QPushButton, str]] = None, keep=(),
                descriptions: Optional[Dict[QPushButton, str]] = None) -> int:
    """Compact every push button inside ``row`` except ``keep``; returns how many were converted."""
    names, descriptions = names or {}, descriptions or {}
    for button in keep:
        button.setProperty(KEEP_FULL_PROPERTY, True)
    converted = 0
    for button in row.findChildren(QPushButton):
        if compact(button, names.get(button), descriptions.get(button, "")) is not None:
            converted += 1
    return converted


def compact_toolbar(view) -> int:
    """Name, describe and compact every toolbar button of the workspace view."""
    names, descriptions = {}, {}
    for attribute, (name, description) in DESCRIPTIONS.items():
        button = getattr(view, attribute, None)
        if isinstance(button, QPushButton):
            names[button], descriptions[button] = name, description
    keep = (view.btn_clear_filter,) if getattr(view, "btn_clear_filter", None) is not None else ()
    return sum(compact_row(row, names, keep, descriptions) for row in (view.row1_widget, view.row2_widget))


def _line_width(layout) -> int:
    """Width of a FlowLayout's items on one line."""
    widths = [layout.itemAt(i).sizeHint().width() for i in range(layout.count()) if not layout.itemAt(i).isEmpty()]
    return sum(widths) + layout.spacing() * max(0, len(widths) - 1)


def fit(view) -> None:
    """Size the floating toolbar to its content, capped at the canvas width; row 2 wraps."""
    frame = getattr(view, "toolbar_frame", None)
    if frame is None:
        return
    layout = frame.layout()
    margins = layout.contentsMargins()
    natural = view.row1_widget.sizeHint().width()
    if view.row2_widget.isVisible() or not view.row2_widget.isHidden():
        natural = max(natural, _line_width(view.row2_widget.layout()))
    available = max(200, view.viewport().width() - 2 * FRAME_MARGIN)
    width = min(natural + margins.left() + margins.right(), available)
    layout.invalidate()
    height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()
    frame.setFixedSize(width, height)
    frame.move(FRAME_MARGIN, FRAME_MARGIN)


def apply_preferences(view, toggle_more_tools) -> None:
    """Settings → Workspace start-up choices: second row open, default ghost-link similarity."""
    from core.services.knowledge.workspace_preferences import preferences
    prefs = preferences(getattr(view, "_ctx", None))
    if prefs is not None:
        view.slider_ghost_threshold.setValue(prefs.get("ghost_threshold"))
        if prefs.get("show_more_tools") and view.row2_widget.isHidden():
            toggle_more_tools()
            return
    fit(view)
