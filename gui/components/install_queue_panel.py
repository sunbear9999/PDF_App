"""Everything being downloaded or installed now, with Cancel, in one place.

It shows the application's queue, so an installation started before Settings was closed is
still here, and can still be cancelled, when Settings is opened again.
"""
from __future__ import annotations

from typing import Dict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from core.services.system.install_manager import InstallJob, InstallState
from gui.icons.widgets import with_icon

MAX_ERROR_CHARS = 600
SHOWN_ENDED = frozenset({InstallState.FAILED, InstallState.CANCELLED})


class InstallJobRow(QFrame):
    def __init__(self, manager, key: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._manager, self._key = manager, key
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        self.title, self.message = QLabel(self), QLabel(self)
        for label in (self.title, self.message):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.bar = QProgressBar(self)
        self.bar.setFixedHeight(10)
        self.bar.setTextVisible(False)
        self.cancel_button = with_icon(QPushButton("Cancel", self), "close")
        self.copy_button = with_icon(QPushButton("Copy details", self), "copy")
        self.dismiss_button = QPushButton("Dismiss", self)
        self.cancel_button.clicked.connect(lambda: manager.cancel(key))
        self.copy_button.clicked.connect(self._copy)
        self.dismiss_button.clicked.connect(lambda: manager.dismiss(key))
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        for button in (self.cancel_button, self.copy_button, self.dismiss_button):
            top.addWidget(button)
        layout.addLayout(top)
        layout.addWidget(self.message)
        layout.addWidget(self.bar)

    def show_job(self, job: InstallJob) -> None:
        failed = job.state is InstallState.FAILED
        self.title.setText(job.label)
        self.message.setText(job.message[:MAX_ERROR_CHARS])
        self.bar.setVisible(job.active and job.state is not InstallState.QUEUED)
        self.bar.setRange(0, 100 if job.percent >= 0 else 0)        # 0..0 shows "busy"
        self.bar.setValue(max(0, job.percent))
        self.cancel_button.setVisible(job.active)
        self.cancel_button.setEnabled(job.state is not InstallState.CANCELLING)
        self.cancel_button.setAccessibleName(f"Cancel {job.label}")
        self.copy_button.setVisible(failed)
        self.dismiss_button.setVisible(not job.active)

    def _copy(self) -> None:
        job = self._manager.job(self._key)
        if job is not None:
            QApplication.clipboard().setText(job.details)


class InstallQueuePanel(QWidget):
    """Hidden while there is nothing to show."""

    def __init__(self, manager, parent: QWidget) -> None:
        super().__init__(parent)
        self._manager, self._rows = manager, {}  # type: ignore[var-annotated]
        self._rows: Dict[str, InstallJobRow]
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        manager.changed.connect(self._refresh)
        self._refresh()

    def _refresh(self, _key: str = "") -> None:
        jobs = [job for job in self._manager.jobs() if job.active or job.state in SHOWN_ENDED]
        for key in set(self._rows) - {job.key for job in jobs}:
            row = self._rows.pop(key)
            self._layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        for position, job in enumerate(jobs):
            row = self._rows.get(job.key)
            if row is None:
                row = self._rows[job.key] = InstallJobRow(self._manager, job.key, self)
            if self._layout.indexOf(row) != position:
                self._layout.insertWidget(position, row)
            row.show_job(job)
        self.setVisible(bool(jobs))
