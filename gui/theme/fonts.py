"""Interface fonts: the same family on every system, sized from the system's own setting.

Document content keeps its own fonts; this is only for the application's interface.
"""
from __future__ import annotations

import os
import sys

from PySide6.QtGui import QFont, QFontDatabase

from core.utils import app_paths

INTERFACE_FAMILY = "Inter"
# Used for scripts and symbols Inter does not contain; Qt adds the system's own after these.
_FALLBACKS = {
    "win32": ["Segoe UI", "Segoe UI Symbol"],
    "darwin": ["Helvetica Neue"],
}
_LINUX_FALLBACKS = ["Noto Sans", "DejaVu Sans"]
MONO_FAMILIES = ["Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "Liberation Mono"]
REFERENCE_POINT_SIZE = 9.0          # normal interface size on Windows and most Linux desktops
MAX_TEXT_SCALE = 1.6


def interface_families() -> list:
    return [INTERFACE_FAMILY, *_FALLBACKS.get(sys.platform, _LINUX_FALLBACKS)]


def install_fonts(app) -> bool:
    """Load the bundled font and use it at the system's text size. False if it is missing."""
    folder = app_paths.resource("assets", "fonts", "inter")
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    loaded = [QFontDatabase.addApplicationFont(os.path.join(folder, name)) for name in names
              if name.endswith(".ttf")]
    system = app.font()
    font = QFont(system)
    if any(index >= 0 for index in loaded):
        font.setFamilies(interface_families())
    else:
        print("[Fonts] The bundled interface font is missing; using the system font.")
    if system.pointSizeF() > 0:
        font.setPointSizeF(min(max(system.pointSizeF(), REFERENCE_POINT_SIZE),
                               REFERENCE_POINT_SIZE * MAX_TEXT_SCALE))
    app.setFont(font)
    return any(index >= 0 for index in loaded)


def ui_font(point_size: float, weight=QFont.Weight.Normal) -> QFont:
    """Interface font at a fixed size, for painted items such as board cards."""
    font = QFont()
    font.setFamilies(interface_families())
    font.setPointSizeF(point_size)
    font.setWeight(weight)
    return font


def bold_font(point_size: float) -> QFont:
    return ui_font(point_size, QFont.Weight.Bold)


def mono_css() -> str:
    """Value for a style sheet's ``font-family``. "monospace" alone means nothing to Windows."""
    return ", ".join(f"'{name}'" for name in MONO_FAMILIES) + ", monospace"
