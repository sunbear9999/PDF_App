"""Draws icons at the exact size and scaling needed, in the colour of the text beside them."""
from __future__ import annotations

import os
import weakref
from collections import OrderedDict
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QApplication

from core.utils import app_paths
from gui.icons.registry import FILES, ROLE_COLORS, resolve

MAX_CACHED = 600
_theme = {"text_main": "#e6e6e6", "text_muted": "#8a8a8a", "success": "#2ecc71", "error": "#e74c3c",
          "warning": "#f39c12"}
_pixmaps: "OrderedDict[tuple, QPixmap]" = OrderedDict()


def set_theme(theme: dict) -> None:
    """Called by the theme manager. Icons read the colours when they are next painted."""
    _theme.update({key: theme[key] for key in _theme if theme.get(key)})


def theme_color(role: str) -> QColor:
    return QColor(_theme.get(role) or _theme["text_main"])


def tint_color(color: str) -> QColor:
    """A theme role such as "success", which follows the theme, or a fixed colour."""
    return theme_color(color) if color in _theme else QColor(color)


@lru_cache(maxsize=None)
def _source(name: str) -> str:
    file = FILES[name]
    with open(app_paths.resource("assets", "icons", "lucide", file.lstrip("*") + ".svg"), encoding="utf-8") as handle:
        svg = handle.read()
    return svg.replace('fill="none"', 'fill="currentColor"', 1) if file.startswith("*") else svg


def svg(name: str, color: QColor) -> bytes:
    return _source(name).replace("currentColor", color.name()).encode("utf-8")


def draw(painter: QPainter, rect: QRectF, name: str, color: QColor) -> None:
    """Paint an icon into ``rect`` (logical pixels), for cards, lists and other painted views."""
    rect, device = QRectF(rect), painter.device()
    ratio = (device.devicePixelRatioF() if device is not None else 1.0) * abs(painter.worldTransform().m11() or 1.0)
    side = min(rect.width(), rect.height())
    image = pixmap(name, max(1, round(side * ratio)), color)
    target = QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawPixmap(target, image, QRectF(image.rect()))
    painter.restore()


def pixmap(name: str, pixels: int, color: QColor) -> QPixmap:
    """A square drawing of ``pixels`` device pixels."""
    key = (name, pixels, color.rgba())
    found = _pixmaps.get(key)
    if found is not None:
        _pixmaps.move_to_end(key)
        return found
    image = QPixmap(pixels, pixels)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setOpacity(color.alphaF())
    QSvgRenderer(QByteArray(svg(name, color))).render(painter, QRectF(0, 0, pixels, pixels))
    painter.end()
    _pixmaps[key] = image
    while len(_pixmaps) > MAX_CACHED:
        _pixmaps.popitem(last=False)
    return image


class _Engine(QIconEngine):
    """``owner`` lends its text colour, so an icon matches whatever style its button has."""

    def __init__(self, name: str, owner=None, color: str = "") -> None:
        super().__init__()
        self._name, self._color = name, color
        self._owner = weakref.ref(owner) if owner is not None else None

    def _palette(self) -> Optional[QPalette]:
        owner = self._owner() if self._owner else None
        try:
            return owner.palette() if owner is not None else None
        except RuntimeError:                # the widget is being deleted
            return None

    def _tint(self, mode, state) -> QColor:
        if mode == QIcon.Mode.Disabled:
            palette = self._palette()
            muted = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText) if palette else None
            color = QColor(muted) if muted else theme_color("text_muted")
            color.setAlphaF(0.55)
            return color
        if self._color:
            return tint_color(self._color)
        if self._name in ROLE_COLORS:
            return theme_color(ROLE_COLORS[self._name])
        if mode == QIcon.Mode.Selected:
            return QApplication.palette().color(QPalette.ColorRole.HighlightedText)
        palette = self._palette()
        if palette is None:
            return theme_color("text_main")
        owner = self._owner()
        if state == QIcon.State.On and isinstance(owner, QAbstractButton) and owner.isChecked() and not owner.styleSheet():
            return QColor("#ffffff")        # what the application style uses for a checked button
        return palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText)

    def paint(self, painter, rect, mode, state) -> None:
        draw(painter, QRectF(rect), self._name, self._tint(mode, state))

    def pixmap(self, size, mode, state) -> QPixmap:
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size, mode, state, scale) -> QPixmap:
        side = min(size.width(), size.height()) * scale          # Qt gives ``size`` in logical pixels
        image = QPixmap(pixmap(self._name, max(1, round(side)), self._tint(mode, state)))
        image.setDevicePixelRatio(scale)
        return image

    def actualSize(self, size, _mode, _state) -> QSize:
        side = min(size.width(), size.height())
        return QSize(side, side)

    def iconName(self) -> str:
        return self._name

    def isNull(self) -> bool:
        return False

    def clone(self):
        copy = _Engine(self._name, self._owner() if self._owner else None, self._color)
        _clones.append(copy)                # Qt owns it, but Python must not collect it
        return copy


_clones: list = []


def icon(name: str, owner=None, color: str = "") -> QIcon:
    """Icon for a name (or an old symbol). An unknown one gives an empty icon, never an error."""
    resolved = resolve(name)
    return QIcon(_Engine(resolved, owner, color)) if resolved else QIcon()
