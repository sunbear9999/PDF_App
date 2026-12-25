"""Quick-add dialog for "Add to To-do…": title, note, list, group, parent, steps, status, due.

Prefilled from the add point's request; the group defaults to the kind's group (or the
list's redirect, when the user leaves it on "Default"). Lists and groups load off Qt.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget,
)

from core.models import todo_models as m
from core.registries.todo_registry import get_todo_registry
from gui.components.todo_commands import TodoCommands, shared_commands
from gui.icons import add_item
from gui.utils.window_fit import fit_to_screen

# status -> (icon, label), used by every to-do view
STATUS_LABELS = {"todo": ("todo", "To do"), "ongoing": ("play", "Ongoing"), "waiting": ("pause", "Waiting"),
                 "done": ("todo_done", "Done"), "dropped": ("dropped", "Dropped")}
PRIORITY_LABELS = ("No priority", "! Important", "!! Urgent")
DEFAULT_GROUP, TOP_OF_LIST = "__default__", ""
STEPS_HINT = "Sub-steps, one per line (optional)"


class TodoQuickAddDialog(QDialog):
    def __init__(self, app_context, request: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx, self.request = app_context, dict(request)
        self.setWindowTitle("Add to To-do")
        self.setMinimumWidth(380)
        self._reads = TodoCommands(app_context, self)
        self._items: List[Dict[str, Any]] = []
        self._build()
        self._reads.read("lists", self._lists_loaded)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit(str(self.request.get("title") or ""))
        self.note = QPlainTextEdit(str(self.request.get("note") or ""))
        self.note.setPlaceholderText("Note — e.g. “find more disagreements”")
        self.note.setFixedHeight(70)
        self.list_combo, self.group_combo, self.parent_combo = QComboBox(), QComboBox(), QComboBox()
        self.list_combo.currentIndexChanged.connect(self._list_changed)
        self.group_combo.currentIndexChanged.connect(self._fill_parents)
        self.steps = QPlainTextEdit("\n".join(self.request.get("steps") or []))
        self.steps.setPlaceholderText(STEPS_HINT)
        self.steps.setFixedHeight(64)
        self.status = QComboBox()
        for key, (name, label) in STATUS_LABELS.items():
            if key != "dropped":
                add_item(self.status, name, label, key)
        self.priority = QComboBox()
        self.priority.addItems(list(PRIORITY_LABELS))
        due_row = QHBoxLayout()
        self.has_due = QCheckBox("Due")
        self.due = QDateEdit(QDate.currentDate())
        self.due.setCalendarPopup(True)
        self.due.setEnabled(False)
        self.has_due.toggled.connect(self.due.setEnabled)
        due_row.addWidget(self.has_due)
        due_row.addWidget(self.due, 1)
        for label, widget in (("Title", self.title), ("Note", self.note), ("List", self.list_combo),
                              ("Group", self.group_combo), ("Under", self.parent_combo), ("Steps", self.steps),
                              ("Status", self.status), ("Priority", self.priority)):
            form.addRow(label, widget)
        form.addRow("", self._row_widget(due_row))
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.title.selectAll()
        self.title.setFocus()

    def _row_widget(self, row: QHBoxLayout) -> QWidget:
        holder = QWidget(self)
        row.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(row)
        return holder

    # ---------------------------------------------------------------- loading
    def _lists_loaded(self, lists: Any) -> None:
        self.list_combo.blockSignals(True)
        self.list_combo.clear()
        self.list_combo.addItem("Active list", "")
        for row in lists or []:
            self.list_combo.addItem(row["title"], row["list_id"])
        self.list_combo.blockSignals(False)
        self._list_changed()

    def _list_changed(self, *_args) -> None:
        self._fill_groups([])
        self._reads.read("tree", self._tree_loaded, list_id=self.list_combo.currentData() or "")

    def _tree_loaded(self, tree: Any) -> None:
        self._items = [i for i in (tree or {}).get("items", []) if i["status"] in m.OPEN_STATUSES]
        self._fill_groups((tree or {}).get("groups", []))

    def _fill_groups(self, groups: List[Dict[str, Any]]) -> None:
        kind = get_todo_registry().kind(self.request.get("kind") or "task")
        default = get_todo_registry().group(kind.group) if kind and kind.group else None
        self.group_combo.blockSignals(True)
        self.group_combo.clear()
        self.group_combo.addItem(f"Default ({default.label})" if default else "Default (top of list)", DEFAULT_GROUP)
        self.group_combo.addItem("Top of list (no group)", TOP_OF_LIST)
        seen = set()
        for group in groups:
            seen.add(group.get("group_key"))
            add_item(self.group_combo, group.get("icon") or "", group["title"],
                     group.get("group_key") or f"id:{group['group_id']}")
        for spec in get_todo_registry().groups():
            if spec.key not in seen:
                add_item(self.group_combo, spec.icon, spec.label, spec.key)
        self._group_ids = {g.get("group_key") or f"id:{g['group_id']}": g["group_id"] for g in groups}
        self.group_combo.blockSignals(False)
        self._fill_parents()

    def _fill_parents(self, *_args) -> None:
        data = self.group_combo.currentData()
        group_id = self._group_ids.get(data) if hasattr(self, "_group_ids") else None
        self.parent_combo.clear()
        self.parent_combo.addItem("— nothing (its own item) —", "")
        for item in self._items:
            if item.get("group_id") == group_id and not item.get("parent_id") and group_id:
                self.parent_combo.addItem(item["title"][:70], item["item_id"])

    # ----------------------------------------------------------------- result
    def built_request(self) -> Dict[str, Any]:
        request = dict(self.request)
        request["title"] = self.title.text().strip() or request.get("title") or ""
        request["note"] = self.note.toPlainText().strip()
        request["list_id"] = self.list_combo.currentData() or ""
        group = self.group_combo.currentData()
        if str(group).startswith("id:"):
            request["group_id"] = self._group_ids.get(group) or ""
        elif group != DEFAULT_GROUP:
            request["group_key"] = "" if group in (TOP_OF_LIST, None) else group
        if self.parent_combo.currentData():
            request["parent_id"] = self.parent_combo.currentData()
        request["steps"] = [line for line in self.steps.toPlainText().splitlines() if line.strip()]
        request["status"] = self.status.currentData()
        request["priority"] = self.priority.currentIndex()
        request["due"] = self.due.date().toString(Qt.DateFormat.ISODate) if self.has_due.isChecked() else None
        return request

    def accept(self) -> None:
        if not self.title.text().strip():
            self.title.setFocus()
            return
        request = self.built_request()
        from gui.components.todo_add import announce
        shared_commands(self.ctx).write("add", lambda result: announce(self.ctx, result, request), request=request)
        super().accept()

    def done(self, result: int) -> None:
        self._reads.shutdown()
        super().done(result)


def open_quick_add(app_context, request: Dict[str, Any], parent: Optional[QWidget] = None):
    manager = getattr(app_context, "dialog_manager", None)
    factory = lambda: TodoQuickAddDialog(app_context, request, parent)   # noqa: E731
    if manager is None:
        dialog = factory()
        fit_to_screen(dialog).show()
        return dialog
    return manager.show(TodoQuickAddDialog, key="todo.quick_add", singleton=False, factory=factory)
