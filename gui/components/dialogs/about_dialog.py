"""Help → About Papyrus, and Help → Export Diagnostics (read it first, then save it yourself)."""
from __future__ import annotations

import os
import time
from typing import Any, List, Optional

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTabWidget,
                               QVBoxLayout, QWidget)

from core.evaluation.journal_data import FILES
from core.services.notifications import notify
from core.services.system.diagnostics import build_report
from core.utils import app_paths
from core.version import APP_NAME, RELEASE_STAGE, SOURCE_URL, __version__

ABOUT_KEY, DIAGNOSTICS_KEY = "about", "diagnostics"
ABOUT_ACTION, DIAGNOSTICS_ACTION = "app.about", "app.export_diagnostics"


def _bundled_text(name: str) -> str:
    try:
        with open(app_paths.resource(name), encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return f"{name} is missing from this copy. You can read it at {SOURCE_URL}"


def _reader(text: str, name: str, parent: QWidget) -> QPlainTextEdit:
    view = QPlainTextEdit(text, parent)
    view.setReadOnly(True)
    view.setAccessibleName(name)
    return view


def _data_sources(app_context: Any) -> str:
    """Which copy of each dataset is in use, then where they come from."""
    data = getattr(getattr(app_context, "core", None), "journal_data", None)
    lines = []
    for kind in FILES if data is not None else ():
        info = data.info(kind)
        lines.append(f"{data.label(kind)}: {int(info['row_count']):,} entries, {info.get('licence', '')}" if info
                     else f"{data.label(kind)}: {data.problems.get(kind, 'cannot be read')}")
    lines.append("Open English WordNet 2026 (English dictionary), CC BY 4.0")
    readme = _bundled_text(os.path.join("assets", "journal_data", "README.txt"))
    return "In use\n" + "\n".join(lines) + "\n\n" + readme


class AboutDialog(QDialog):
    def __init__(self, app_context: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        summary = QLabel(f"<h2>{APP_NAME} {__version__} {RELEASE_STAGE}</h2>"
                         "<p>A research workspace that keeps your documents on your computer.</p>"
                         "<p>Free software under the GNU Affero General Public License, version 3. "
                         "You may use, share and change it; it comes without any warranty.</p>")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        tabs = QTabWidget(self)
        tabs.addTab(_reader(_bundled_text("LICENSE"), "Licence", self), "Licence")
        tabs.addTab(_reader(_bundled_text("THIRD_PARTY_NOTICES.txt"), "Third-party notices", self), "Third-party notices")
        tabs.addTab(_reader(_data_sources(app_context), "Data sources", self), "Data sources")
        layout.addWidget(tabs, 1)
        row = QHBoxLayout()
        source = QPushButton("Source code")
        source.setToolTip(f"Opens {SOURCE_URL} in your browser")
        source.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SOURCE_URL)))
        diagnostics = QPushButton("Export diagnostics…")
        diagnostics.clicked.connect(lambda: open_diagnostics(app_context, self.parentWidget()))
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        for button in (source, diagnostics):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)


def describe_screens() -> List[str]:
    lines = []
    for number, screen in enumerate(QGuiApplication.screens(), start=1):
        size, room = screen.size(), screen.availableGeometry().size()
        lines.append(f"Screen {number}: {size.width()}x{size.height()} at {screen.devicePixelRatio() * 100:.0f}%, "
                     f"{room.width()}x{room.height()} usable, {screen.logicalDotsPerInch():.0f} dpi")
    return lines + [f"Drawn with: {QGuiApplication.platformName()}"]


def _plugins(app_context: Any) -> dict:
    loaded = getattr(getattr(app_context, "core", None), "_loaded_plugins", None) or []
    return {str(getattr(plugin, "plugin_id", "?")): str(getattr(plugin, "version", "")) for plugin, _api in loaded}


class DiagnosticsDialog(QDialog):
    def __init__(self, app_context: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export diagnostics")
        self.resize(680, 480)
        layout = QVBoxLayout(self)
        intro = QLabel("This describes your computer and what went wrong, for a bug report. It holds no documents, "
                       "notes, chats, prompts, keys or file names, and <b>Papyrus sends it nowhere</b>. "
                       "Read it below; remove anything you like before you save it.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.report = QPlainTextEdit(build_report(
            describe_screens(), QSettings("PDFMultitool", "Workspace").allKeys(), _plugins(app_context)), self)
        self.report.setAccessibleName("Diagnostics report")
        self.report.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.report, 1)
        row = QHBoxLayout()
        row.addStretch()
        for label, slot in (("Copy", self._copy), ("Save…", self._save), ("Close", self.close)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.report.toPlainText())
        notify("Diagnostics copied.", "success", key="diagnostics")

    def _save(self) -> None:
        name = f"papyrus-diagnostics-{time.strftime('%Y%m%d-%H%M')}.txt"
        path, _kind = QFileDialog.getSaveFileName(self, "Save diagnostics", os.path.join(os.path.expanduser("~"), name),
                                                  "Text (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(self.report.toPlainText())
        except OSError as exc:
            notify(f"The file could not be saved: {exc.strerror or exc}", "error", key="diagnostics")
            return
        notify(f"Diagnostics saved as {os.path.basename(path)}.", "success", key="diagnostics")


def open_about(app_context: Any, parent: Optional[QWidget] = None) -> AboutDialog:
    return app_context.dialog_manager.show(AboutDialog, key=ABOUT_KEY, singleton=True,
                                           factory=lambda: _deleted_on_close(AboutDialog(app_context, parent)))


def open_diagnostics(app_context: Any, parent: Optional[QWidget] = None) -> DiagnosticsDialog:
    return app_context.dialog_manager.show(DiagnosticsDialog, key=DIAGNOSTICS_KEY, singleton=True,
                                           factory=lambda: _deleted_on_close(DiagnosticsDialog(app_context, parent)))


def _deleted_on_close(dialog: QDialog) -> QDialog:
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    return dialog
