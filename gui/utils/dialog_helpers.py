"""
gui/utils/dialog_helpers.py

Shared helpers for styling and configuring Papyrus dialogs.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from gui.theme.live_style import themed_style
from gui.utils.window_fit import secondary_window_flags

# Standard Papyrus window flags for secondary windows.
# See gui/utils/window_fit.py for how they differ between Linux and Windows.
_PAPYRUS_DIALOG_FLAGS: Qt.WindowType = secondary_window_flags()


def _dialog_style(t: dict) -> str:
    return f"""
        QDialog {{ background-color: {t['bg_main']}; color: {t['text_main']}; }}
        QLabel {{ color: {t['text_main']}; font-weight: bold; }}
        QGroupBox {{ color: {t['text_main']}; border: 1px solid {t['border']}; border-radius: 6px; margin-top: 8px; padding: 8px; }}
        QListWidget, QTabWidget::pane, QTextEdit, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
            background-color: {t['bg_panel']};
            color: {t['text_main']};
            border: 1px solid {t['border']};
            border-radius: 4px;
            padding: 5px 7px;
            selection-background-color: {t['accent']};
            selection-color: #ffffff;
        }}
        QComboBox::drop-down {{ border-left: 1px solid {t['border']}; width: 22px; }}
        QComboBox QAbstractItemView {{
            background-color: {t['bg_panel']};
            color: {t['text_main']};
            border: 1px solid {t['border']};
            selection-background-color: {t['accent']};
            selection-color: #ffffff;
        }}
        QListWidget::item:selected, QTabBar::tab:selected {{ background-color: {t['accent']}; color: #ffffff; }}
        QPushButton {{ background-color: {t['accent']}; color: #ffffff; border: none; padding: 6px 12px; border-radius: 4px; font-weight: bold; }}
        QPushButton:hover {{ background-color: {t['accent_hover']}; }}
        QPushButton:disabled {{ background-color: {t['bg_input']}; color: {t['text_muted']}; border: 1px solid {t['border']}; }}
        QMenu {{ background-color: {t['bg_panel']}; color: {t['text_main']}; border: 1px solid {t['border']}; }}
    """


def style_dialog_with_theme(
    dialog: QDialog,
    theme: dict,
    extra_styles: str = "",
    *,
    modal: bool = True,
) -> None:
    """
    Apply the Papyrus theme stylesheet to *dialog* (it follows later theme changes) and configure
    window flags so the dialog does not create a separate taskbar entry or
    reveal the desktop panel when Papyrus is fullscreen.

    :param dialog: QDialog to configure.
    :param theme: Theme dict (from ThemeManager.get_theme()).
    :param extra_styles: Additional CSS appended after the default stylesheet.
    :param modal: If True (default), set WindowModal modality so only the main
                  window is blocked rather than the entire application.
                  Pass False for dialogs that will be shown modelessly after
                  styling.
    """
    themed_style(dialog, lambda t: _dialog_style(t) + extra_styles, theme)

    # Apply Papyrus-standard flags: no taskbar entry, no fullscreen panel reveal.
    dialog.setWindowFlags(_PAPYRUS_DIALOG_FLAGS)
    if modal:
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
