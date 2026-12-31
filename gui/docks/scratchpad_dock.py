"""Scratchpad dock: free text saved with the project.

Each dock shows one saved pad (``ScratchpadService``). Typing is autosaved after a
short pause, off the Qt thread; ``save_state`` (project backup) saves at once.
The pad is tied to the dock's object name, so a restored layout reopens it. The
picker opens any saved pad here, including app pads such as "To find", whose
appended lines arrive live (``GuiEvent.SCRATCHPAD_CHANGED``) without touching the
cursor or what the user typed.
"""
from __future__ import annotations

import uuid
from typing import Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QToolButton, QVBoxLayout, QWidget)

from core.events.domains.gui_events import GuiEvent
from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_tasks import ArtifactTaskRunner

AUTOSAVE_MS = 1200
PLACEHOLDER = "Jot down quick thoughts here. Saved with the project."


class ScratchpadWidget(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.pad_id, self.revision, self.title_text = str(uuid.uuid4()), 0, "Scratchpad"
        self._dirty, self._bound, self._dock_name = False, False, ""
        self._saves = ArtifactTaskRunner(ctx, self, service_name="scratchpad_service")
        self._loads = ArtifactTaskRunner(ctx, self, service_name="scratchpad_service")
        self._saves.completed.connect(self._saved)
        self._saves.failed.connect(self._report)
        self._loads.completed.connect(self._loaded)
        self._loads.failed.connect(self._report)
        self._lists = ArtifactTaskRunner(ctx, self, service_name="scratchpad_service")
        self._lists.completed.connect(self._listed)
        self._build()
        self.autosave = QTimer(self)
        self.autosave.setSingleShot(True)
        self.autosave.setInterval(AUTOSAVE_MS)
        self.autosave.timeout.connect(self.save_async)
        self._connections = []
        bus = getattr(ctx, "bus", None)
        for name, slot in (("gui_action_requested", self._on_gui), ("project_loaded", self._project_loaded),
                           ("project_clearing_started", self._project_clearing)):
            signal = getattr(bus, name, None)
            if signal is not None:
                signal.connect(slot)
                self._connections.append((signal, slot))

    def update_theme(self, theme: dict) -> None:
        self.setStyleSheet(f"background-color: {theme['bg_input']}; color: {theme['text_main']}; border: none;")

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        self.picker = QComboBox(self)
        self.picker.setToolTip("Open another saved scratchpad in this dock.")
        self.picker.activated.connect(self._picked)
        self.title = QLineEdit(self)
        self.title.setPlaceholderText("Scratchpad title")
        self.title.editingFinished.connect(self._title_edited)
        self.new_button, self.delete_button = QToolButton(self), QToolButton(self)
        bind_artifact_action(self.ctx, self, "notes.scratchpad_new", "New Scratchpad Page", self.new_pad,
                             "toolbar:scratchpad", self.new_button)
        bind_artifact_action(self.ctx, self, "notes.scratchpad_delete", "Delete Scratchpad Page", self.delete_pad,
                             "toolbar:scratchpad", self.delete_button)
        self.new_button.clicked.connect(self.new_pad)
        self.delete_button.clicked.connect(self.delete_pad)
        row.addWidget(self.title, 1)
        row.addWidget(self.picker)
        row.addWidget(self.new_button)
        row.addWidget(self.delete_button)
        layout.addLayout(row)
        self.editor = QPlainTextEdit(self)
        self.editor.setPlaceholderText(PLACEHOLDER)
        self.editor.textChanged.connect(self._edited)
        layout.addWidget(self.editor, 1)
        self.status = QLabel("", self)
        layout.addWidget(self.status)

    # ------------------------------------------------------------- binding
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._bound:
            self._bound = True
            self._bind_to_dock()

    def _bind_to_dock(self) -> None:
        dock = self.parentWidget()
        self._dock_name = dock.objectName() if dock is not None else ""
        if self._dock_name:
            self._loads.start("pad_for_dock", dock=self._dock_name)
        self._refresh_picker()

    def open_pad(self, pad_id: str) -> None:
        """Show a saved pad here (the current one is saved first)."""
        self.save_async()
        if not self._bound:                          # opened right after spawning: skip the layout lookup
            self._bound = True
            dock = self.parentWidget()
            self._dock_name = dock.objectName() if dock is not None else ""
        self._loads.start("get_pad", pad_id=pad_id)

    def _loaded(self, operation: str) -> None:
        result, self._loads.result = self._loads.result, None
        if not result:
            return                                   # no saved pad for this dock yet: stay blank
        self._show_pad(result)
        if operation == "get_pad" and self._dock_name:
            self._dirty = True                       # tie the opened pad to this dock
            self.autosave.start()

    def _show_pad(self, pad) -> None:
        self.pad_id, self.revision, self.title_text = pad["id"], int(pad.get("revision") or 0), pad.get("title") or ""
        self.title.setText(self.title_text)
        self.editor.blockSignals(True)
        self.editor.setPlainText(pad.get("text") or "")
        self.editor.blockSignals(False)
        self._dirty = False
        self.status.setText(f"Saved · {self.title_text}")
        self._refresh_picker()

    def _refresh_picker(self) -> None:
        if getattr(self.ctx, "scratchpad_service", None) is not None:
            self._lists.start("list_pads")

    def _listed(self, _operation: str) -> None:
        result, self._lists.result = self._lists.result, None
        self._fill_picker(result or [])

    def _fill_picker(self, pads) -> None:
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem("Open saved…", "")
        for pad in pads:
            if pad["id"] != self.pad_id:
                self.picker.addItem(f"{pad['title']} ({pad['chars']} chars)", pad["id"])
        self.picker.setEnabled(self.picker.count() > 1)
        self.picker.blockSignals(False)

    def _picked(self, index: int) -> None:
        pad_id = self.picker.itemData(index)
        if pad_id:
            self.open_pad(pad_id)
        self.picker.setCurrentIndex(0)

    # --------------------------------------------------------------- saving
    def _edited(self) -> None:
        self._dirty = True
        self.status.setText("Editing…")
        self.autosave.start()

    def _title_edited(self) -> None:
        if self.title.text().strip() and self.title.text().strip() != self.title_text:
            self.title_text = self.title.text().strip()
            self._dirty = True
            self.autosave.start()

    def _save_arguments(self):
        return dict(pad_id=self.pad_id, text=self.editor.toPlainText(), title=self.title_text,
                    base_revision=self.revision, dock=self._dock_name)

    def save_async(self) -> None:
        if self._dirty and (self.editor.toPlainText().strip() or self.revision):
            self._dirty = False
            self._saves.start("save_pad", **self._save_arguments())

    def save_state(self) -> None:
        """Project backup: save now (one small metadata write)."""
        service = getattr(self.ctx, "scratchpad_service", None)
        if service is None or not self._dirty or not (self.editor.toPlainText().strip() or self.revision):
            return
        try:
            self._apply_saved(service.save_pad(**self._save_arguments()))
            self._dirty = False
        except ValueError as error:
            self._report(str(error))

    def _saved(self, _operation: str) -> None:
        result, self._saves.result = self._saves.result, None
        if result:
            self._apply_saved(result)

    def _apply_saved(self, result) -> None:
        if result.get("id") != self.pad_id:
            return
        self.revision = max(self.revision, int(result.get("revision") or 0))
        if result.get("merged"):
            self._append_missing(result["text"].splitlines())
        self.status.setText(f"Saved · {self.title_text}")

    # ------------------------------------------------------------ app adds
    def _on_gui(self, event, payload) -> None:
        if event != GuiEvent.SCRATCHPAD_CHANGED or getattr(payload, "pad_id", "") != self.pad_id:
            return
        self._append_missing(list(payload.appended))
        self.revision = max(self.revision, int(payload.revision or 0))

    def _append_missing(self, lines) -> None:
        text = self.editor.toPlainText()
        missing = [line for line in lines if line and line not in text]
        if not missing:
            return
        cursor = self.editor.textCursor()
        position = cursor.position()
        self.editor.blockSignals(True)
        end = self.editor.textCursor()
        end.movePosition(end.MoveOperation.End)
        end.insertText(("\n" if text and not text.endswith("\n") else "") + "\n".join(missing) + "\n")
        cursor.setPosition(min(position, len(self.editor.toPlainText())))
        self.editor.setTextCursor(cursor)
        self.editor.blockSignals(False)
        self.status.setText(f"Added {len(missing)} line(s) · {self.title_text}")

    # ------------------------------------------------------ new and delete
    def new_pad(self) -> None:
        self.save_async()
        self._reset_blank()

    def _reset_blank(self) -> None:
        self.pad_id, self.revision, self.title_text = str(uuid.uuid4()), 0, "Scratchpad"
        self.title.setText(self.title_text)
        self.editor.blockSignals(True)
        self.editor.clear()
        self.editor.blockSignals(False)
        self._dirty = False
        self.status.setText("New scratchpad · saved once you type")
        self._refresh_picker()

    def delete_pad(self) -> None:
        manager = getattr(self.ctx, "dialog_manager", None)
        box = QMessageBox(QMessageBox.Icon.Question, "Delete scratchpad",
                          f"Delete “{self.title_text}” from the project? This cannot be undone.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        answer = manager.exec_modal(box) if manager is not None else box.exec()
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._saves.start("delete_pad", pad_id=self.pad_id)
        self._dirty = False
        self._reset_blank()

    # ---------------------------------------------------------- lifecycle
    def _project_loaded(self, *_args) -> None:
        self._dirty = False                          # never carry text into another project
        self._reset_blank()
        if self._bound:
            self._bind_to_dock()

    def _project_clearing(self, *_args) -> None:
        self.save_state()
        self.autosave.stop()
        self._loads.cancel()
        self._lists.cancel()

    def _report(self, message: str) -> None:
        self.status.setText(str(message))

    def shutdown(self) -> None:
        self.save_state()
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections = []
        self._saves.shutdown()
        self._loads.shutdown()
        self._lists.shutdown()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)


def open_pad_in_dock(ctx, pad_id: str) -> Optional[ScratchpadWidget]:
    """Show ``pad_id`` in a scratchpad dock: one already showing it, else a new dock."""
    manager = getattr(ctx, "dock_manager", None)
    if manager is None:
        return None
    for dock in manager.get_instances("scratchpads"):
        widget = dock.widget()
        if isinstance(widget, ScratchpadWidget) and widget.pad_id == pad_id:
            dock.show()
            dock.raise_()
            return widget
    dock = manager.spawn("scratchpads")
    widget = dock.widget() if dock is not None else None
    if isinstance(widget, ScratchpadWidget):
        widget.open_pad(pad_id)
        return widget
    return None
