"""Small note box anchored inside a viewer: create, read, edit, recolour and delete linked notes.

The box is a child ``QFrame`` of the viewer's viewport, never a window, so fullscreen and the
taskbar are left alone. All storage work runs off the Qt thread through one ``ArtifactTaskRunner``
fed by a private queue: the runner cancels whatever is running when ``start`` is called while
busy, so the box only starts the next operation after the previous one has finished.

Guards that keep newer edits safe:
- ``dirty`` is true only while the text differs from the last saved snapshot.
- Saves for the same note coalesce; revisions are read from the latest snapshot when the save
  actually runs, and every write is followed by a fresh ``note_snapshot``.
- A failed save keeps the typed text and the dirty flag, so nothing is lost.
- Esc closes without saving (the highlight stays); clicking outside saves typed text first.
"""
import uuid

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
                               QPlainTextEdit, QVBoxLayout, QWidget)

from core.services.notifications import NotificationAction, notify
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.hint_button import HintButton
from gui.components.note_to_workspace import LABEL as TO_BOARD, place_notes
from gui.components.note_undo import UNDO_ACTION, register_undo
from gui.icons import with_icon

PALETTE = (("Yellow", "#ffe500"), ("Green", "#00cc66"), ("Blue", "#3399ff"), ("Purple", "#b366ff"), ("Red", "#ff4d4d"))
PLACEHOLDER = "Type your note here"
MAX_LINES = 8
WIDTH = 320
MARGIN = 6
STATUS_MS = 1600


class _NoteEdit(QPlainTextEdit):
    """Enter saves, Shift+Enter adds a line, Esc closes."""

    def __init__(self, popover):
        super().__init__(popover)
        self.popover = popover

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.popover.save()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.popover.close_box(save=False)
            event.accept()
            return
        super().keyPressEvent(event)


class NotePopover(QFrame):
    closed = Signal()
    opened = 0                  # notes shown since Papyrus started; tutorials notice the next one

    def __init__(self, ctx, host):
        super().__init__(host)
        self.ctx, self.host = ctx, host
        self.setObjectName("NotePopover")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setCursor(Qt.CursorShape.ArrowCursor)      # not the text cursor of the page underneath
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("#NotePopover { background: palette(base); border: 1px solid palette(mid); border-radius: 8px; }"
                           "#NotePopover QPlainTextEdit { border: none; background: transparent; }"
                           "#NotePopover QToolButton { border: none; padding: 2px 4px; border-radius: 4px; }"
                           "#NotePopover QToolButton:hover { background: palette(alternate-base); }")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 3)
        shadow.setColor(QColor(0, 0, 0, 90))
        self.setGraphicsEffect(shadow)
        self.runner = ArtifactTaskRunner(ctx, self, service_name="reference_note_service")
        self.runner.completed.connect(self._completed)
        self.runner.failed.connect(self._failed)
        self.runner.busy_changed.connect(self._busy)
        self.queue, self.running = [], None
        self.ids, self.index, self.snapshots = [], 0, {}
        self.selection, self.creating, self.save_after_create = None, False, False
        self.dirty, self.loading, self.closing, self.save_on_close = False, False, False, True
        self.anchor = QRect()
        self._build()
        self.hide()

    # ----- layout -------------------------------------------------------------------------------
    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        self.edit = _NoteEdit(self)
        self.edit.setPlaceholderText(PLACEHOLDER)
        self.edit.setAccessibleName("Note text")
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.edit.textChanged.connect(self._text_changed)
        layout.addWidget(self.edit)
        footer = QHBoxLayout()
        footer.setSpacing(2)
        self.swatches = []
        for name, color in PALETTE:
            button = self._button("", f"Highlight color: {name}", lambda *_, c=color: self.set_color(c))
            with_icon(button, "dot", "", color)
            button.setProperty("swatch", color)
            footer.addWidget(button)
            self.swatches.append(button)
        footer.addStretch(1)
        self.prev_btn = self._button("‹", "Previous overlapping note", self.previous)
        self.counter = QLabel("", self)
        self.next_btn = self._button("›", "Next overlapping note", self.next)
        for widget in (self.prev_btn, self.counter, self.next_btn):
            footer.addWidget(widget)
        self.board_btn = with_icon(self._button("", "Add to Workspace: put this note on the open board as a card",
                                                self.add_to_board), "pin")
        self.open_btn = with_icon(self._button("", "Open the full note view", self.open_full), "external")
        self.delete_btn = with_icon(self._button("", "Delete this highlight and its note (Undo is offered)", self.delete), "delete")
        self.save_btn = self._button("Save", "Save the note (Enter). Shift+Enter starts a new line.", self.save)
        for widget in (self.board_btn, self.open_btn, self.delete_btn, self.save_btn):
            footer.addWidget(widget)
        layout.addLayout(footer)
        self.status = QLabel("", self)
        self.status.setStyleSheet("color: palette(mid); font-size: 11px;")
        self.status.hide()
        layout.addWidget(self.status)
        self.status_timer = QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.timeout.connect(self.status.hide)
        self._register_help()

    def _button(self, text, tip, callback):
        button = HintButton(self)
        button.setText(text)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.clicked.connect(callback)
        return button

    def _register_help(self):
        from gui.components.artifact_actions import bind_artifact_action
        for identity, label, method in (("notes.popover.save", "Save Note", self.save),
                                        ("notes.popover.close", "Close Note Box", self.close_without_saving),
                                        ("notes.popover.delete", "Delete Highlight", self.delete),
                                        ("notes.popover.add_to_board", TO_BOARD, self.add_to_board),
                                        ("notes.popover.previous", "Previous Overlapping Note", self.previous),
                                        ("notes.popover.next", "Next Overlapping Note", self.next),
                                        ("notes.popover.open_dock", "Open Note in Notes", self.open_full)):
            bind_artifact_action(self.ctx, self, identity, label, method, "notes:popover")
        self.setWhatsThis("Small note box. Type a note and press Enter to save; Shift+Enter starts a new line. "
                          "Esc closes and keeps the highlight. Click outside to save typed text and close. "
                          "Pick a dot to change the color; the pin adds the note to the open board; the bin deletes the highlight, with Undo in the notice.")

    # ----- opening ------------------------------------------------------------------------------
    def open_selection(self, selection, anchor):
        """Save the highlight at once, then let the user type an optional note."""
        service = getattr(self.ctx, "reference_note_service", None)
        if service is None:
            notify("Open a project before saving a highlight.", "warning", key="note_popover_no_project")
            return False
        self._reset(anchor)
        self.selection, self.creating = dict(selection), True
        self._set_status("Saving highlight…", fade=False)
        self._enqueue("save_selection", lambda: {"selection": self.selection, "body": "",
                      "expected_project": service.project_identity, "request_id": str(uuid.uuid4())}, self._created)
        self._show()
        return True

    def open_notes(self, highlight_ids, anchor):
        ids = [str(value) for value in dict.fromkeys(highlight_ids or ()) if str(value).startswith("LinkedNote|")]
        if not ids:
            return False
        self._reset(anchor)
        self.ids = ids
        self._load_current()
        self._show()
        NotePopover.opened += 1
        return True

    def _reset(self, anchor):
        if self.dirty:
            self._queue_body_save()
        self.ids, self.index, self.selection, self.creating, self.save_after_create = [], 0, None, False, False
        self.closing, self.save_on_close = False, True
        self.anchor = QRect(anchor)
        self._set_text("")

    def _show(self):
        self._sync_controls()
        self._place()
        self.show()
        self.raise_()
        self.edit.setFocus(Qt.FocusReason.PopupFocusReason)
        QApplication.instance().installEventFilter(self)

    def _place(self):
        self.setFixedWidth(min(WIDTH, max(200, self.host.width() - 2 * MARGIN)))
        self.layout().activate()
        lines = max(1, min(MAX_LINES, int(self.edit.document().size().height())))
        self.edit.setFixedHeight(int(self.edit.fontMetrics().lineSpacing() * lines + 12))
        self.adjustSize()
        width, height = self.width(), self.sizeHint().height()
        x = max(MARGIN, min(self.anchor.left(), self.host.width() - width - MARGIN))
        y = self.anchor.bottom() + MARGIN
        if y + height > self.host.height() - MARGIN:
            y = self.anchor.top() - height - MARGIN
        self.move(x, max(MARGIN, y))

    # ----- current note -------------------------------------------------------------------------
    @property
    def current_id(self):
        return self.ids[self.index] if 0 <= self.index < len(self.ids) else None

    def _load_current(self):
        highlight_id = self.current_id
        if highlight_id is None:
            return
        if highlight_id in self.snapshots:
            self._set_text(self.snapshots[highlight_id].get("content", ""))
        self._enqueue("note_snapshot", lambda h=highlight_id: {"highlight_id": h}, lambda s, h=highlight_id: self._snapshot(h, s))
        self._sync_controls()

    def _snapshot(self, highlight_id, snapshot):
        self.snapshots[highlight_id] = snapshot
        if highlight_id == self.current_id:
            if not self.dirty:
                self._set_text(snapshot.get("content", ""))
            else:
                self.dirty = self.edit.toPlainText() != snapshot.get("content", "")
            self._sync_controls()

    def _set_text(self, text):
        self.loading = True
        self.edit.setPlainText(text)
        self.loading = False
        self.dirty = False
        if self.isVisible():
            self._place()
        self._sync_controls()

    def _text_changed(self):
        if self.loading:
            return
        snapshot = self.snapshots.get(self.current_id) or {}
        self.dirty = self.edit.toPlainText() != snapshot.get("content", "")
        self._place()
        self._sync_controls()

    def _sync_controls(self):
        many = len(self.ids) > 1
        for widget in (self.prev_btn, self.counter, self.next_btn):
            widget.setVisible(many)
        self.counter.setText(f"{self.index + 1} of {len(self.ids)}" if many else "")
        ready = self.current_id in self.snapshots
        self.save_btn.setEnabled(self.dirty)
        for widget in (self.board_btn, self.delete_btn, self.open_btn, *self.swatches):
            widget.setEnabled(ready)
        color = (self.snapshots.get(self.current_id) or {}).get("color") or (self.selection or {}).get("color")
        for button in self.swatches:
            swatch = str(button.property("swatch"))
            with_icon(button, "swatch_on" if swatch.lower() == str(color or "").lower() else "dot", "", swatch)

    # ----- commands -----------------------------------------------------------------------------
    def save(self):
        if self.creating:
            self.save_after_create = True
            return
        if self.dirty and self.current_id:
            self._queue_body_save()
            self._set_status("Saving…", fade=False)

    def _queue_body_save(self):
        highlight_id, text = self.current_id, self.edit.toPlainText()
        if highlight_id is None:
            return
        for entry in self.queue:
            if entry["op"] == "modify" and entry.get("body_for") == highlight_id:
                entry["text"] = text
                return
        entry = {"op": "modify", "body_for": highlight_id, "text": text}
        entry["build"] = lambda e=entry, h=highlight_id: self._modify_args(h, "body", body=e["text"])
        entry["done"] = lambda _r, h=highlight_id: self._written(h, "Saved")
        self.queue.append(entry)
        self._refresh_after(highlight_id)
        self._pump()

    def set_color(self, color):
        highlight_id = self.current_id
        if highlight_id is None:
            return
        self._enqueue("modify", lambda h=highlight_id: self._modify_args(h, "color", color=color),
                      lambda _r, h=highlight_id: self._written(h, "Color changed"))
        self._refresh_after(highlight_id)

    def add_to_board(self):
        """Typed text is saved first, so the card carries it. The box stays open."""
        highlight_id = self.current_id
        if highlight_id not in self.snapshots:
            return
        if self.dirty:
            self._queue_body_save()
        self._enqueue("note_snapshot", lambda h=highlight_id: {"highlight_id": h},
                      lambda s, h=highlight_id: self._set_status(place_notes(self.ctx, [{**s, "annot_id": h}])))

    def delete(self):
        highlight_id = self.current_id
        if highlight_id is None:
            return
        self.dirty = False
        self._enqueue("modify", lambda h=highlight_id: self._modify_args(h, "delete"),
                      lambda result, h=highlight_id: self._deleted(h, result))

    def previous(self):
        self._switch(-1)

    def next(self):
        self._switch(1)

    def _switch(self, step):
        if len(self.ids) < 2:
            return
        if self.dirty:
            self._queue_body_save()
        self.index = (self.index + step) % len(self.ids)
        self.dirty = False
        self._load_current()

    def open_full(self):
        if self.current_id:
            from gui.components.dialogs.linked_note_dialog import open_linked_notes
            ids = list(self.ids)
            self.close_box(save=True)
            open_linked_notes(self.ctx, ids, parent=self.host.window())

    def mouseMoveEvent(self, event):
        event.accept()              # the page underneath would react to what lies behind the box

    def close_without_saving(self):
        self.close_box(save=False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_box(save=False)
            event.accept()
            return
        super().keyPressEvent(event)

    def close_box(self, *, save=True):
        if save and self.dirty:
            self._queue_body_save()
        self.dirty, self.save_on_close = False, save  # Esc discards typed text; the highlight stays
        self.closing = True
        QApplication.instance().removeEventFilter(self)
        self.hide()
        self.closed.emit()
        self._finish_if_idle()

    def _finish_if_idle(self):
        if self.closing and not self.queue and self.running is None and not self.isVisible():
            self.snapshots.clear()

    # ----- results ------------------------------------------------------------------------------
    def _created(self, result):
        self.creating = False
        highlight_id = (result or {}).get("highlight_id")
        if not highlight_id:
            return
        self.ids, self.index = [highlight_id], 0
        self._set_status("Highlight saved")
        typed = self.edit.toPlainText()
        self._enqueue("note_snapshot", lambda: {"highlight_id": highlight_id}, lambda s: self._after_create(highlight_id, s, typed))

    def _after_create(self, highlight_id, snapshot, _typed):
        self.snapshots[highlight_id] = snapshot
        self.dirty = self.edit.toPlainText() != snapshot.get("content", "")
        self._sync_controls()
        if self.dirty and (self.save_after_create or (self.closing and self.save_on_close)):
            self._queue_body_save()
        self.save_after_create = False

    def _written(self, highlight_id, message):
        if highlight_id == self.current_id and self.isVisible():
            self._set_status(message)

    def _deleted(self, highlight_id, result):
        self.snapshots.pop(highlight_id, None)
        if highlight_id in self.ids:
            self.ids.remove(highlight_id)
            self.index = min(self.index, max(0, len(self.ids) - 1))
        record = (result or {}).get("restore")
        service = getattr(self.ctx, "reference_note_service", None)
        if record and service is not None and register_undo(service):
            notify("Highlight deleted.", "info", key=f"note_deleted:{highlight_id}", cooldown=0,
                   action=NotificationAction("Undo", UNDO_ACTION, {"record": record, "project": list(service.project_identity)}))
        else:
            notify("Highlight deleted.", "info", key=f"note_deleted:{highlight_id}", cooldown=0)
        if self.ids:
            self._load_current()
        elif self.isVisible():
            self.close_box(save=False)

    def _refresh_after(self, highlight_id):
        self._enqueue("note_snapshot", lambda h=highlight_id: {"highlight_id": h},
                      lambda s, h=highlight_id: self._snapshot(h, s))

    def _modify_args(self, highlight_id, command, **extra):
        snapshot = self.snapshots[highlight_id]
        return {"annotation_id": snapshot["annotation_id"], "command": command, "expected_revision": snapshot["revision"],
                "expected_note_revision": snapshot["note_revision"], "expected_project": snapshot["project_identity"], **extra}

    # ----- queue --------------------------------------------------------------------------------
    def _enqueue(self, op, build, done):
        self.queue.append({"op": op, "build": build, "done": done})
        self._pump()

    def _pump(self):
        if self.running is not None or self.runner.busy or not self.queue:
            return
        entry = self.queue.pop(0)
        try:
            arguments = entry["build"]()
        except (KeyError, TypeError):
            self._pump()  # the note this entry needs is gone (deleted or never loaded)
            return
        self.running = entry
        if not self.runner.start(entry["op"], **arguments):
            self.running = None
            self.queue.clear()
            notify("Open a project before editing notes.", "warning", key="note_popover_no_project")

    def _completed(self, _operation):
        entry, result = self.running, self.runner.result
        if entry is not None:
            entry["done"](result)

    def _failed(self, error):
        entry = self.running
        if entry is None:
            return
        if entry["op"] == "save_selection":
            self.creating = False
            self.close_box(save=False)
        notify(f"Note not saved: {error}" if entry["op"] != "note_snapshot" else f"Note could not be read: {error}",
               "warning", key="note_popover_failed")
        if self.current_id and entry["op"] == "modify":
            self.queue = [e for e in self.queue if e["op"] != "modify"]
            self._refresh_after(self.current_id)  # stale revision: reload, keep the typed text dirty
        if self.isVisible():
            self._set_status("Not saved — see the notice.")

    def _busy(self, busy):
        if not busy:
            self.running = None
            self._pump()
            self._finish_if_idle()

    def _set_status(self, text, *, fade=True):
        self.status.setText(text)
        self.status.setVisible(bool(text))
        self.status_timer.stop()
        if fade and text:
            self.status_timer.start(STATUS_MS)
        if self.isVisible():
            self._place()

    # ----- outside clicks -----------------------------------------------------------------------
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress and self.isVisible():
            point = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else QPoint()
            inside = self.rect().contains(self.mapFromGlobal(point))
            if not inside and isinstance(watched, QWidget) and watched.window() is self.window():
                self.close_box(save=True)
        return False

    def closeEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().closeEvent(event)


def open_note_popover(ctx, host, *, highlight_ids=None, selection=None, anchor=None):
    """Open the one note box that belongs to ``host`` (a viewer's viewport or panel)."""
    popover = getattr(host, "_note_popover", None)
    try:
        valid = popover is not None and popover.parent() is host
    except RuntimeError:
        valid = False
    if not valid:
        popover = NotePopover(ctx, host)
        host._note_popover = popover
    anchor = QRect(anchor) if anchor is not None else QRect(host.width() // 3, host.height() // 3, 1, 1)
    if selection is not None:
        return popover if popover.open_selection(selection, anchor) else None
    return popover if popover.open_notes(highlight_ids, anchor) else None
