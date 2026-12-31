"""Put icons on buttons, menu entries, tabs, list entries and labels.

``with_icon(target, name, text)`` works for all of them and returns ``target``. ``name`` may be an
icon name or, for plugin content, an emoji; one Papyrus has no drawing for stays in the text.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from PySide6.QtCore import QByteArray, QEvent, QObject, QRectF, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QTextDocument
from PySide6.QtWidgets import QAbstractButton, QLabel, QMenu, QTreeWidgetItem, QWidget

from gui.icons import engine
from gui.icons.registry import ROLE_COLORS, resolve, split_symbol

LABEL_ICON = 16
LABEL_GAP = 6
NAME_PROPERTY = "papyrus_icon"
HELP_ICON = re.compile(r"\{icon:(\w+)\}")


def icon_name(target: Any) -> str:
    """The icon ``with_icon`` put on a widget or action; "" when it has none."""
    return str(target.property(NAME_PROPERTY) or "")


def with_icon(target: Any, name: str, text: Optional[str] = None, color: str = "") -> Any:
    """Set the icon, and the text when given. An empty ``name`` removes the icon.

    ``color`` is empty (the text colour), a theme role such as "success", or a fixed colour."""
    resolved = resolve(name)
    if isinstance(target, QObject):
        target.setProperty(NAME_PROPERTY, resolved)
    if text is None and name and not resolved:
        text = _text(target)
    if text is not None:
        _set_text(target, f"{name} {text}".strip() if name and not resolved else text)
    if isinstance(target, QLabel):
        _label_icon(target, resolved, color)
        return target
    image = engine.icon(resolved, target if isinstance(target, QAbstractButton) else None, color)
    if isinstance(target, QTreeWidgetItem):
        target.setIcon(0, image)
    else:
        target.setIcon(image)
    return target


def with_label(target: Any, label: str) -> Any:
    """For a label that may start with an emoji (plugins, older registrations)."""
    name, text = split_symbol(label)
    return with_icon(target, name, text)


def add_tab(tabs: Any, widget: QWidget, name: str, text: str) -> int:
    return tabs.addTab(widget, engine.icon(name, tabs), text)


def add_item(combo: Any, name: str, text: str, data: Any = None) -> None:
    """Entry of a combo box or list; an unknown symbol stays in the text."""
    known = resolve(name)
    combo.addItem(engine.icon(known) if known else QIcon(), text if known else f"{name or ''} {text}".strip(), data)


def icon_html(name: str, size: int = LABEL_ICON, color: str = "") -> str:
    """The icon as an image for rich text (chat bubbles, reports, labels with several icons)."""
    name = resolve(name)
    if not name:
        return ""
    tint = engine.tint_color(color) if color else engine.theme_color(ROLE_COLORS.get(name, "text_main"))
    from PySide6.QtCore import QBuffer, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    engine.pixmap(name, size * 3, tint).save(buffer, "PNG")
    return (f'<img src="data:image/png;base64,{bytes(data.toBase64()).decode("ascii")}" width="{size}" '
            f'height="{size}" style="vertical-align: middle;" />')


def set_help_markdown(browser: Any, text: str) -> None:
    """Show Markdown in which ``{icon:save}`` stands for a drawing (help topics name buttons this way)."""
    document = browser.document()
    size = browser.fontMetrics().height()
    tint = browser.palette().color(browser.foregroundRole())

    used = {}

    def picture(match: re.Match) -> str:
        name = resolve(match.group(1))
        if not name:
            return ""
        used[name] = engine.pixmap(name, size, tint)
        return f"![{name}](papyrus-icon:{name})"
    from core.help.markup import show_labels
    browser.setMarkdown(HELP_ICON.sub(picture, show_labels(text)))
    for name, image in used.items():            # loading a text forgets the pictures of the one before
        document.addResource(QTextDocument.ResourceType.ImageResource, QUrl(f"papyrus-icon:{name}"), image)
    document.markContentsDirty(0, document.characterCount())


def _text(target: Any) -> str:
    if isinstance(target, QMenu):
        return target.title()
    return target.text(0) if isinstance(target, QTreeWidgetItem) else target.text()


def _set_text(target: Any, text: str) -> None:
    if isinstance(target, QMenu):
        target.setTitle(text)
    elif isinstance(target, QTreeWidgetItem):
        target.setText(0, text)
    elif isinstance(target, QAction) or hasattr(target, "setText"):
        target.setText(text)


class _LabelIcon(QWidget):
    """Sits in the label's left margin and follows its size, font and colours."""

    def __init__(self, label: QLabel) -> None:
        super().__init__(label)
        self.name, self.color = "", ""
        self._margin = label.contentsMargins().left()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        label.installEventFilter(self)

    def show_icon(self, name: str, color: str) -> None:
        label = self.parentWidget()
        self.name, self.color = name, color
        margins = label.contentsMargins()
        margins.setLeft(self._margin + (LABEL_ICON + LABEL_GAP if name else 0))
        label.setContentsMargins(margins)
        self.setVisible(bool(name))
        self._place()
        self.update()

    def _place(self) -> None:
        label = self.parentWidget()
        area, line = label.contentsRect(), max(label.fontMetrics().height(), LABEL_ICON)
        left = area.left() - LABEL_ICON - LABEL_GAP
        if label.alignment() & Qt.AlignmentFlag.AlignHCenter:
            left += max(0, (area.width() - label.sizeHint().width() + LABEL_ICON + LABEL_GAP) // 2)
        lines_fit = area.height() < 2 * line
        middle = area.center().y() if lines_fit or not label.wordWrap() else area.top() + line // 2
        self.setGeometry(max(0, left), max(0, middle - LABEL_ICON // 2), LABEL_ICON, LABEL_ICON)

    def eventFilter(self, _label: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self._place()
        elif event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self.update()
        return False

    def paintEvent(self, _event: QEvent) -> None:
        if not self.name:
            return
        if self.color or self.name in ROLE_COLORS:
            tint = engine.tint_color(self.color) if self.color else engine.theme_color(ROLE_COLORS[self.name])
        else:
            tint = self.parentWidget().palette().color(self.parentWidget().foregroundRole())
        painter = QPainter(self)
        engine.draw(painter, QRectF(self.rect()), self.name, tint)
        painter.end()


def _label_icon(label: QLabel, name: str, color: str) -> None:
    holder = label.findChild(_LabelIcon, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if holder is None:
        if not name:
            return
        holder = _LabelIcon(label)
    holder.show_icon(name, color)


def with_spec(target: Any, spec: Any) -> Any:
    """For registered actions and buttons: ``spec.icon`` (name or emoji) and ``spec.label``."""
    name, text = split_symbol(spec.label)
    return with_icon(target, getattr(spec, "icon", "") or name, text)
