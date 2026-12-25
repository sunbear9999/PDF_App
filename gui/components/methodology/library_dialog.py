"""The Methodology Library window: documents, profiles and licences.

A thin view over ``MethodologyService``: reads run through one ArtifactTaskRunner, quick
changes through an ``EditQueue``, imports and indexing as background jobs that keep running
when the window is closed.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from core.events.domains.help_events import HelpIntent, HelpPayload
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.methodology.commands import SERVICE, EditQueue, SourceOpener, service_of
from gui.components.methodology.documents_tab import DocumentsTab
from gui.components.methodology.profiles_tab import ProfilesTab

GEOMETRY_KEY = "methodology/library_geometry"
HELP_TOPIC = "core.methodology.overview"


class MethodologyLibraryDialog(QDialog):
    def __init__(self, app_context: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx, self.service = app_context, service_of(app_context)
        self.setWindowTitle("Methodology Library")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumSize(640, 420)
        self.resize(980, 640)
        saved = QSettings("PDFMultitool", "Workspace").value(GEOMETRY_KEY)
        if saved is not None:
            self.restoreGeometry(saved)
        self.runner = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self.edits = EditQueue(app_context, self)
        self.opener = SourceOpener(app_context, self.say, self)
        self._place: Dict[str, str] = {}
        self._build()
        self._connect()
        self.reload()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel("Research-methods books that guide Brainstorm in every project. They are kept apart from your "
                       "project's sources and are never searched as evidence.", self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.tabs = QTabWidget(self)
        self.tabs.setUsesScrollButtons(False)
        self.documents = DocumentsTab(self)
        self.profiles = ProfilesTab(self)
        self.licences = QPlainTextEdit(self)
        self.licences.setReadOnly(True)
        self.licences.setAccessibleName("Licences and attribution")
        for widget, title in ((self.documents, "Documents"), (self.profiles, "Profiles"),
                              (self.licences, "Licences && attribution")):
            self.tabs.addTab(widget, title)
        layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Library status")
        self.bar = QProgressBar(self)
        self.bar.setMaximumWidth(220)
        self.cancel = QPushButton("Cancel", self)
        self.cancel.setToolTip("Stop this job. Finished documents and finished parts of the index are kept.")
        self.help = QPushButton("Help", self)
        close = QPushButton("Close", self)
        for widget, stretch in ((self.status, 1), (self.bar, 0), (self.cancel, 0), (self.help, 0), (close, 0)):
            row.addWidget(widget, stretch)
        for button in (self.cancel, self.help, close):
            button.setAutoDefault(False)
        layout.addLayout(row)
        close.clicked.connect(self.close)
        self.help.clicked.connect(self._show_help)
        self._show_progress(self.service.tasks.jobs.busy)

    def _connect(self) -> None:
        jobs = self.service.tasks.jobs
        self.runner.completed.connect(self._loaded)
        self.runner.failed.connect(self.say)
        self.edits.failed.connect(self.say)
        self.edits.done.connect(self.profiles.edited)
        jobs.changed.connect(self.reload)
        jobs.progress.connect(self._progress)
        jobs.busy_changed.connect(self._show_progress)
        # Methods, not lambdas: Qt drops these connections with the window, and the jobs outlive it.
        jobs.failed.connect(self._job_failed)
        jobs.succeeded.connect(self._job_succeeded)
        jobs.cancelled.connect(self._job_cancelled)
        self.cancel.clicked.connect(jobs.cancel)

    # ---------------------------------------------------------------- state
    def reload(self) -> None:
        self.runner.start("overview")

    def _loaded(self, _operation: str) -> None:
        overview = self.runner.result or {}
        self.documents.show_overview(overview)
        self.profiles.show_overview(overview)
        self.licences.setPlainText(_licence_text(overview))
        if self._place:
            place, self._place = self._place, {}
            self.documents.select(place.get("source_id", ""))
            self.profiles.select(place.get("profile_id", ""))

    def show_place(self, tab: str = "", profile_id: str = "", source_id: str = "") -> None:
        if tab == "profiles" or profile_id:
            self.tabs.setCurrentWidget(self.profiles)
        elif tab == "documents" or source_id:
            self.tabs.setCurrentWidget(self.documents)
        if profile_id or source_id:
            self._place = {"profile_id": profile_id, "source_id": source_id}
            self.reload()

    def say(self, text: str) -> None:
        self.status.setText(str(text))

    def _job_failed(self, _kind: str, message: str) -> None:
        self.say(message)

    def _job_succeeded(self, _kind: str, _result: Any) -> None:
        self.say("")

    def _job_cancelled(self, _kind: str) -> None:
        self.say("Stopped.")

    def _progress(self, _kind: str, message: str, current: int, total: int) -> None:
        self.say(message + (f" ({current} of {total})" if total else "…"))
        self.bar.setRange(0, total)
        self.bar.setValue(current)

    def _show_progress(self, busy: bool) -> None:
        self.bar.setVisible(busy)
        self.cancel.setVisible(busy)
        if busy:
            self.bar.setRange(0, 0)

    def _show_help(self) -> None:
        self.ctx.bus.help_action_requested.emit(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id=HELP_TOPIC))

    def closeEvent(self, event) -> None:
        QSettings("PDFMultitool", "Workspace").setValue(GEOMETRY_KEY, self.saveGeometry())
        for part in (self.runner, self.edits, self.opener, self.documents):
            part.shutdown()
        super().closeEvent(event)


def _licence_text(overview: Dict[str, Any]) -> str:
    parts = [overview.get("notice") or "The notices for the included books are missing from this installation."]
    missing = overview.get("not_included") or []
    if missing:
        parts.append("RECOMMENDED BUT NOT INCLUDED\n" + "\n".join(
            f"{book['title']}: {book.get('reason', '')} {book.get('source_url', '')}".strip() for book in missing))
    added = [d for d in overview.get("documents", []) if d["origin"] != "bundled"]
    if added:
        parts.append("DOCUMENTS YOU ADDED\n" + "\n".join(
            f"{d['title']}: {d['metadata'].get('licence') or d['metadata'].get('stated_rights') or 'licence not recorded'}"
            for d in added))
    return "\n\n".join(parts)


__all__ = ["MethodologyLibraryDialog"]
