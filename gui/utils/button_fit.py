"""No button is ever cut off.

``keep_buttons_whole(root)`` covers every button, drop-down and tab bar under ``root``, including
those added later. With enough room nothing changes. In a narrow place a button shrinks: one with
an icon shows only the icon, one without ends in "…". Hovering it, or reaching it with Tab, shows
the full name (``hover_label``). ``button.text()`` always stays the full text.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QLabel, QPushButton, QRadioButton, QScrollArea, QStyle,
                               QStyleOptionButton, QStyleOptionComboBox, QStyleOptionToolButton, QStylePainter,
                               QTabBar, QToolButton, QVBoxLayout, QWidget)

from gui.icons import icon_name
from gui.utils.hover_label import hide_label, hide_other, is_showing, show_label

TEXT_WIDTH = 64          # narrowest button without an icon: a few letters and "…"
COMBO_WIDTH = 72
KEEP_WIDTH = 120         # an explicit minimum up to this size is a design choice; leave it
CHOICE_WIDTH = 110       # tick boxes and radio buttons
CHOICES = (QCheckBox, QRadioButton)
CHOICE_DRAWING = (QStyle.ControlElement.CE_CheckBox, QStyle.ControlElement.CE_RadioButton)
BUTTONS = (QPushButton, QToolButton, *CHOICES)
SHORT_TEXT = 3           # "+", "-", "Aa": never worth shortening
LONG_LABEL = 180         # a longer one-line label wraps instead of widening the whole dock
_SHOW = (QEvent.Type.Enter, QEvent.Type.FocusIn)
_HIDE = (QEvent.Type.Leave, QEvent.Type.FocusOut, QEvent.Type.Hide, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel)
_TAB_KEYS = (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)


def _plain(text: str) -> str:
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&").strip()


class _TitleFit(QObject):
    """A heading that gives way to the buttons beside it: it goes, instead of showing half a word."""

    def __init__(self, label: QLabel) -> None:
        super().__init__(label)
        self.label = label
        label.setToolTip(label.toolTip() or label.text())
        label.installEventFilter(self)

    def eventFilter(self, _object, event) -> bool:
        return event.type() == QEvent.Type.Paint and \
            self.label.contentsRect().width() < self.label.fontMetrics().horizontalAdvance(self.label.text())


def give_way(label: QLabel) -> None:
    label._papyrus_fit = _TitleFit(label)


def is_cut(widget: QWidget) -> bool:
    """True when an edge (of a scroll area, say) hides part of ``widget``'s width."""
    shown = widget.visibleRegion().boundingRect()
    return not shown.isEmpty() and shown.width() < widget.width() - 1


class _ButtonFit(QObject):
    """Draws one button shortened when it is narrower than its text, and names it on hover."""

    def __init__(self, button: QAbstractButton) -> None:
        super().__init__(button)
        self.button = button
        button.installEventFilter(self)
        self.update_minimum()

    def update_minimum(self) -> None:
        """Allow the layout to shrink the button down to its short form."""
        button = self.button
        text = _plain(button.text())
        if button.minimumWidth() == button.maximumWidth() or not text or (len(text) <= SHORT_TEXT and button.icon().isNull()):
            return
        previous = button.property("papyrus_short_width")
        if button.minimumWidth() > KEEP_WIDTH or button.minimumWidth() in (0, previous):
            if isinstance(button, CHOICES):
                short = CHOICE_WIDTH
            else:
                short = TEXT_WIDTH if button.icon().isNull() else button.iconSize().width() + 16
            short = min(short, button.sizeHint().width())
            if short != button.minimumWidth():
                button.setProperty("papyrus_short_width", short)
                button.setMinimumWidth(short)

    def is_short(self) -> bool:
        button, text = self.button, _plain(self.button.text())
        if (len(text) <= SHORT_TEXT and button.icon().isNull()) or "\n" in text:
            return False
        if isinstance(button, QToolButton) and button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly \
                and not button.icon().isNull():
            return False
        return button.width() < button.sizeHint().width() and self._room() < button.fontMetrics().horizontalAdvance(text)

    def _room(self) -> int:
        """Width left for the text: what the button has beyond its padding, icon and arrow."""
        button = self.button
        natural = button.fontMetrics().horizontalAdvance(_plain(button.text()))
        return button.width() - max(0, button.sizeHint().width() - natural) + 2

    def _paint(self) -> None:
        button = self.button
        painter = QStylePainter(button)
        tool = isinstance(button, QToolButton)
        option = QStyleOptionToolButton() if tool else QStyleOptionButton()
        button.initStyleOption(option)
        if button.icon().isNull():
            option.text = button.fontMetrics().elidedText(_plain(button.text()), Qt.TextElideMode.ElideRight,
                                                          max(self._room(), button.width() - 16)).replace("&", "&&")
        else:
            option.text = ""
            if tool:
                option.toolButtonStyle = Qt.ToolButtonStyle.ToolButtonIconOnly
        if isinstance(button, CHOICES):
            painter.drawControl(CHOICE_DRAWING[isinstance(button, QRadioButton)], option)
        elif tool:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
        else:
            painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.end()

    def eventFilter(self, _object, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Paint:
            if self.is_short():
                self._paint()
                return True
        elif kind in _SHOW:
            if kind == QEvent.Type.Enter:
                hide_other(self.button)         # such as a tab's name, when the pointer moves onto the bar's arrow
            if (kind == QEvent.Type.Enter or event.reason() in _TAB_KEYS) and (self.is_short() or is_cut(self.button)):
                text = _plain(self.button.text()) or self.button.accessibleName()
                if text:
                    show_label(self.button, text, icon_name(self.button) or "")
        elif kind in _HIDE:
            hide_label(self.button)
        return False


class _ComboFit(QObject):
    """Keeps a drop-down wide enough to recognise, and shows its full choice on hover."""

    def __init__(self, combo: QComboBox) -> None:
        super().__init__(combo)
        self.combo = combo
        combo.installEventFilter(self)
        self.update_minimum()

    def update_minimum(self) -> None:
        if self.combo.minimumWidth() == 0:
            self.combo.setMinimumWidth(min(COMBO_WIDTH, max(1, self.combo.sizeHint().width())))

    def is_short(self) -> bool:
        option = QStyleOptionComboBox()
        self.combo.initStyleOption(option)
        field = self.combo.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                                  QStyle.SubControl.SC_ComboBoxEditField, self.combo)
        return self.combo.fontMetrics().horizontalAdvance(self.combo.currentText()) > field.width()

    def eventFilter(self, _object, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Enter:
            if self.combo.currentText() and (self.is_short() or is_cut(self.combo)):
                show_label(self.combo, self.combo.currentText())
        elif kind in _HIDE:
            hide_label(self.combo)
        return False


class _TabFit(QObject):
    """Shows the full name of a tab whose title is shortened or partly out of view."""

    def __init__(self, bar: QTabBar) -> None:
        super().__init__(bar)
        self.bar, self._shown = bar, -1
        bar.setMouseTracking(True)
        bar.installEventFilter(self)

    def update_minimum(self) -> None:
        """Tab bars already shrink by themselves."""

    def _arrows_from(self) -> int:
        """Where the bar's own scroll arrows start; its width when they are hidden. The arrows belong to Qt and
        are never stored: Python is not told when Qt deletes them."""
        return min([a.x() for a in self.bar.findChildren(QToolButton, options=Qt.FindChildOption.FindDirectChildrenOnly)
                    if a.isVisible()], default=self.bar.width())

    def _view(self) -> QRect:
        """The part of the bar where tabs can be seen: not under its arrows, not scrolled away."""
        view = self.bar.visibleRegion().boundingRect().intersected(self.bar.rect())
        view.setRight(min(view.right(), self._arrows_from() - 1))
        return view

    def is_short(self, index: int) -> bool:
        rect, text = self.bar.tabRect(index), _plain(self.bar.tabText(index))
        icon = 0 if self.bar.tabIcon(index).isNull() else self.bar.iconSize().width() + 4
        return bool(text) and (self.bar.fontMetrics().horizontalAdvance(text) + icon > rect.width() - 8
                               or not self._view().contains(rect))

    def _show(self, index: int) -> None:
        if index == self._shown and (index < 0 or is_showing(self.bar) or not self.is_short(index)):
            return
        self._shown = index
        hide_label(self.bar)
        if index >= 0 and self.is_short(index):
            view = self._view()
            show_label(self.bar, _plain(self.bar.tabText(index)), area=self.bar.tabRect(index).intersected(view),
                       right=view.right() if self._arrows_from() < self.bar.width() else None)

    def eventFilter(self, _object, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            self._show(self.bar.tabAt(event.position().toPoint()))
        elif kind in _HIDE:
            self._shown = -1
            hide_label(self.bar)
        return False


def _fit_one(widget: QWidget) -> None:
    fit = getattr(widget, "_papyrus_fit", None)
    if fit is not None:
        fit.update_minimum()
        return
    if getattr(widget, "_hover_expand", None) is not None:        # workspace icon button: has its own
        return
    kind = type(widget)
    base = next((known for known in BUTTONS if isinstance(widget, known)), None)
    if base is not None:
        fit = _ButtonFit(widget) if kind.paintEvent is base.paintEvent else None
    elif isinstance(widget, QComboBox):
        fit = _ComboFit(widget)
    elif isinstance(widget, QTabBar):
        fit = _TabFit(widget) if kind.mouseMoveEvent is QTabBar.mouseMoveEvent else None
    if fit is not None:
        widget._papyrus_fit = fit


def _wrap_labels(root: QWidget) -> None:
    """Long one-line labels stacked in a column wrap, so they cannot push buttons out of view."""
    for column in root.findChildren(QVBoxLayout):
        for index in range(column.count()):
            label = column.itemAt(index).widget()
            if isinstance(label, QLabel) and not label.wordWrap() and " " in label.text() \
                    and label.pixmap().isNull() and label.minimumWidth() == 0 \
                    and label.sizeHint().width() > LONG_LABEL:
                label.setWordWrap(True)


class _Watcher(QObject):
    """Repeats the pass when the layout under ``root`` changes, for buttons added later."""

    def __init__(self, root: QWidget) -> None:
        super().__init__(root)
        self.root = root
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.refresh)
        root.installEventFilter(self)

    def refresh(self) -> None:
        root = self.root
        for kind in (QAbstractButton, QComboBox, QTabBar):
            for widget in root.findChildren(kind):
                _fit_one(widget)
        _wrap_labels(root)
        for area in root.findChildren(QScrollArea):     # its contents report layout changes to nobody else
            if area.widget() is not None:
                _watch(area.widget())

    def eventFilter(self, _object, event) -> bool:
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Show):
            self._timer.start()
        return False


def _watch(root: QWidget) -> _Watcher:
    watcher: Optional[_Watcher] = getattr(root, "_papyrus_fit_watcher", None)
    if watcher is None:
        watcher = root._papyrus_fit_watcher = _Watcher(root)
    return watcher


def keep_buttons_whole(root: QWidget) -> None:
    _watch(root).refresh()
