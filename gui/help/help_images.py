"""Pictures in help pages and walkthrough steps: ``![alt](image:name.png?width=400)``, see core/help/markup.py.

A picture is never wider than the room for it, and is drawn sharp on high-resolution screens.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter, QTextDocument
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from core.help import markup

SMALLEST = 40
# Links work with the mouse and the keyboard, and nothing else reacts: text that can be selected
# shows a text cursor and looks like a box to type in.
LINKS_ONLY = Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard


def read_image(name: str) -> QImage:
    """A null image when there is no such file."""
    path = markup.image_path(name)
    if not path:
        return QImage()
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    return reader.read()


def shown_width(image: QImage, wanted: int, room: int) -> int:
    return max(SMALLEST, min(wanted or image.width(), room)) if room > 0 else (wanted or image.width())


def add_images(browser, text: str) -> None:
    """Give a text browser that shows ``text`` the pictures it names. Call it after the text was set."""
    document = browser.document()
    room = browser.viewport().width() - 2 * int(document.documentMargin()) - 4
    ratio = browser.devicePixelRatioF()
    for match in markup.IMAGE.finditer(text):
        name, wanted = match.group(2), int(match.group(3) or 0)
        image = read_image(name)
        if image.isNull():
            continue
        width = shown_width(image, wanted, room)
        if round(width * ratio) < image.width():
            image = image.scaledToWidth(round(width * ratio), Qt.TransformationMode.SmoothTransformation)
        image.setDevicePixelRatio(image.width() / width)
        address = f"{markup.IMAGE_SCHEME}{name}" + (f"?width={match.group(3)}" if match.group(3) else "")
        document.addResource(QTextDocument.ResourceType.ImageResource, QUrl(address), image)
    document.markContentsDirty(0, document.characterCount())


class Picture(QWidget):
    """One picture that shrinks with the space it is given."""

    def __init__(self, image: QImage, alt: str, wanted: int = 0, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._image, self._wanted = image, wanted
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName(alt)
        self.setToolTip(alt)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        shown = shown_width(self._image, self._wanted, width)
        return max(1, round(shown * self._image.height() / max(1, self._image.width())))

    def sizeHint(self) -> QSize:
        width = self._wanted or min(self._image.width(), 320)
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(SMALLEST, 1)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        width = shown_width(self._image, self._wanted, self.width())
        painter.drawImage(QRectF(0, 0, width, self.heightForWidth(self.width())), self._image)
        painter.end()


class HelpText(QWidget):
    """Markdown text with pictures between its paragraphs. Used like a label."""

    linkActivated = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._text = ""
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:
        if text == self._text and self._layout.count():
            return
        self._text = text
        while self._layout.count():
            widget = self._layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        for piece in markup.pieces(text):
            widget = self._label(piece) if isinstance(piece, str) else self._picture(*piece)
            self._layout.addWidget(widget)

    def _label(self, text: str) -> QLabel:
        label = QLabel(self)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.MarkdownText)
        label.setTextInteractionFlags(LINKS_ONLY)
        label.linkActivated.connect(self.linkActivated)
        label.setText(text)
        return label

    def _picture(self, alt: str, name: str, width: int) -> QWidget:
        image = read_image(name)
        return self._label(f"*{alt or name}*") if image.isNull() else Picture(image, alt, width, self)
