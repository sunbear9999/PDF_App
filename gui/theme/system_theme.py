"""First-start theme that follows the computer: light, dark or high contrast."""
from __future__ import annotations

from typing import Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

HIGH_CONTRAST = "System high contrast"
DEFAULT_DARK, DEFAULT_LIGHT = "Dark (Default)", "Light"


def wants_high_contrast(app) -> bool:
    hints = app.styleHints()
    try:                                     # Qt 6.10 and later
        return hints.accessibility().contrastPreference() == Qt.ContrastPreference.HighContrast
    except AttributeError:
        return False


def high_contrast_theme(palette: QPalette) -> dict:
    """A theme built only from the colours the user chose in the system settings."""
    role = QPalette.ColorRole
    color = lambda which: palette.color(which).name()  # noqa: E731
    window, text, base = color(role.Window), color(role.WindowText), color(role.Base)
    accent = color(role.Highlight)
    dark = QColor(window).lightnessF() < 0.5
    return {
        "bg_main": window, "bg_panel": window, "bg_input": base, "text_main": text, "text_muted": text,
        "border": text, "accent": accent, "accent_hover": accent, "canvas": window,
        "success": "#3ff23f" if dark else "#005500", "warning": "#ffff00" if dark else "#5c3d00",
        "error": "#ff9a9a" if dark else "#8b0000",
        "ai_bubble": window, "ai_bubble_border": text, "ai_bubble_hover": base,
        "user_bubble": window, "user_bubble_border": text, "user_bubble_hover": base,
    }


def startup_theme(app, settings, system_palette: QPalette, themes) -> Tuple[str, dict]:
    """(name, theme) to start with. High contrast wins; then the user's choice; then, only when
    Papyrus has never run here, the system's light or dark setting."""
    if wants_high_contrast(app):
        return HIGH_CONTRAST, high_contrast_theme(system_palette)
    saved = settings.value("theme", "")
    if saved and themes(saved) is not None:
        return saved, themes(saved)
    first_start = not settings.allKeys()
    light = first_start and app.styleHints().colorScheme() == Qt.ColorScheme.Light
    name = DEFAULT_LIGHT if light else DEFAULT_DARK
    return name, themes(name)
