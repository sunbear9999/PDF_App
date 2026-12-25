"""Detail panel for the selected to-do: title, note, status, priority, due, tags, link, origin.

Edits are sent when a field is finished (title/tags on Enter or focus out, the note after
typing pauses), through the dock's write queue. A "✓ looks done" suggestion shows with
Confirm / Dismiss. Live widgets for linked items mount into ``widget_host``.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from gui.components.flow_layout import FlowLayout
from gui.components.todo_quick_add import STATUS_LABELS
from gui.icons import add_item, with_icon

NOTE_SAVE_MS = 700
PRIORITY_ITEMS = ("No priority", "! Important", "!! Urgent")


class TodoDetail(QFrame):
    edit_requested = Signal(str, dict)          # item_id, fields
    status_requested = Signal(str, str, str)    # item_id, status, reason
    confirm_suggestion = Signal(str)
    dismiss_suggestion = Signal(str)
    jump_requested = Signal(dict)               # the item row

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.item: Optional[Dict[str, Any]] = None
        self._loading = False
        self._note_timer = QTimer(self, singleShot=True, interval=NOTE_SAVE_MS, timeout=self._send_note)
        self._build()
        self.show_item(None)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.suggestion = QFrame(self)
        row = FlowLayout(self.suggestion)
        self.suggestion_label = QLabel(self.suggestion)
        self.suggestion_label.setWordWrap(True)
        confirm, dismiss = with_icon(QPushButton("Mark done", self.suggestion), "check"), QPushButton("Dismiss", self.suggestion)
        confirm.clicked.connect(lambda: self.item and self.confirm_suggestion.emit(self.item["item_id"]))
        dismiss.clicked.connect(lambda: self.item and self.dismiss_suggestion.emit(self.item["item_id"]))
        for widget in (self.suggestion_label, confirm, dismiss):
            row.addWidget(widget)
        layout.addWidget(self.suggestion)
        form = QFormLayout()
        self.title = QLineEdit(self)
        self.title.editingFinished.connect(lambda: self._send({"title": self.title.text()}))
        self.status = QComboBox(self)
        for key, (name, label) in STATUS_LABELS.items():
            add_item(self.status, name, label, key)
        self.status.activated.connect(self._status_chosen)
        self.reason = QLineEdit(self)
        self.reason.setPlaceholderText("Waiting on… (e.g. interlibrary loan)")
        self.reason.editingFinished.connect(self._status_chosen)
        self.priority = QComboBox(self)
        self.priority.addItems(list(PRIORITY_ITEMS))
        self.priority.activated.connect(lambda i: self._send({"priority": i}))
        self.has_due, self.due = QCheckBox("Due", self), QDateEdit(self)
        self.due.setCalendarPopup(True)
        self.has_due.toggled.connect(self._due_changed)
        self.due.dateChanged.connect(self._due_changed)
        due_row = QHBoxLayout()
        due_row.addWidget(self.has_due)
        due_row.addWidget(self.due, 1)
        self.tags = QLineEdit(self)
        self.tags.setPlaceholderText("Tags, comma separated")
        self.tags.editingFinished.connect(
            lambda: self._send({"tags": [t.strip() for t in self.tags.text().split(",") if t.strip()]}))
        self.note = QPlainTextEdit(self)
        self.note.setPlaceholderText("Notes…")
        self.note.textChanged.connect(lambda: None if self._loading else self._note_timer.start())
        for label, widget in (("Title", self.title), ("Status", self.status), ("", self.reason),
                              ("Priority", self.priority), ("Tags", self.tags)):
            form.addRow(label, widget)
        form.addRow("", self._wrap(due_row))
        layout.addLayout(form)
        layout.addWidget(self.note, 1)
        self.widget_host = QVBoxLayout()
        layout.addLayout(self.widget_host)
        footer = QHBoxLayout()
        self.origin = QLabel(self)
        self.origin.setWordWrap(True)
        self.jump = with_icon(QPushButton("Open", self), "external")
        self.jump.clicked.connect(lambda: self.item and self.jump_requested.emit(dict(self.item)))
        footer.addWidget(self.origin, 1)
        footer.addWidget(self.jump)
        layout.addLayout(footer)

    def _wrap(self, row) -> QWidget:
        holder = QWidget(self)
        row.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(row)
        return holder

    # ------------------------------------------------------------------ data
    def show_item(self, item: Optional[Dict[str, Any]], can_jump: bool = False, live=None) -> None:
        """``live(item, parent)`` builds the item's live widget (rebuilt only when the item or its card changes)."""
        if self._note_timer.isActive():
            self._note_timer.stop()
            self._send_note()
        self.item = item
        self._loading = True
        try:
            enabled = item is not None
            for widget in (self.title, self.status, self.priority, self.tags, self.note, self.has_due):
                widget.setEnabled(enabled)
            item = item or {}
            self.title.setText(item.get("title", ""))
            self.status.setCurrentIndex(max(0, self.status.findData(item.get("status", "todo"))))
            self.reason.setText(item.get("status_reason", ""))
            self.reason.setVisible(item.get("status") == "waiting")
            self.priority.setCurrentIndex(int(item.get("priority") or 0))
            self.has_due.setChecked(bool(item.get("due")))
            self.due.setDate(QDate.fromString(item["due"], Qt.DateFormat.ISODate) if item.get("due")
                             else QDate.currentDate())
            self.due.setEnabled(bool(item.get("due")))
            self.tags.setText(", ".join(item.get("tags") or []))
            if self.note.toPlainText() != item.get("note", ""):
                self.note.setPlainText(item.get("note", ""))
            suggestion = item.get("suggestion") or {}
            self.suggestion.setVisible(bool(suggestion.get("reason")) and item.get("status") not in ("done", "dropped"))
            with_icon(self.suggestion_label, "check", f"Looks done: {suggestion.get('reason', '')}")
            origin = item.get("origin") or {}
            created = (item.get("created_at") or "")[:10]
            self.origin.setText(" · ".join(x for x in (origin.get("label", ""), f"Added {created}" if created else "") if x))
            self.jump.setVisible(bool(can_jump))
            self._mount(item, live)
        finally:
            self._loading = False

    def _mount(self, item: Dict[str, Any], live) -> None:
        key = (item.get("item_id"), repr(sorted((item.get("widget") or {}).items())))
        if key == getattr(self, "_live_key", None):
            return
        self._live_key = key
        while self.widget_host.count():
            old = self.widget_host.takeAt(0).widget()
            if old is not None:
                old.deleteLater()
        widget = live(item, self) if live is not None and item.get("widget") else None
        if widget is not None:
            self.widget_host.addWidget(widget)

    def _send(self, fields: Dict[str, Any]) -> None:
        if self._loading or not self.item:
            return
        if all(self.item.get(k) == v for k, v in fields.items()):
            return
        self.item.update(fields)
        self.edit_requested.emit(self.item["item_id"], fields)

    def _send_note(self) -> None:
        self._send({"note": self.note.toPlainText()})

    def _due_changed(self, *_args) -> None:
        self.due.setEnabled(self.has_due.isChecked())
        value = self.due.date().toString(Qt.DateFormat.ISODate) if self.has_due.isChecked() else None
        self._send({"due": value})

    def _status_chosen(self, *_args) -> None:
        if self._loading or not self.item:
            return
        status = self.status.currentData()
        self.reason.setVisible(status == "waiting")
        reason = self.reason.text().strip() if status == "waiting" else ""
        if status == self.item.get("status") and reason == (self.item.get("status_reason") or ""):
            return
        self.item.update(status=status, status_reason=reason)
        self.status_requested.emit(self.item["item_id"], status, reason)

    def flush(self) -> None:
        if self._note_timer.isActive():
            self._note_timer.stop()
            self._send_note()
