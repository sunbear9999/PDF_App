"""“Start a research plan” and “Save as template”: the To-do list's template dialogs.

**Start a research plan** lists the templates (built-in, plugin, yours), shows the chosen
one as an outline, asks for its blanks ("Your research question"), and adds it to the
active To-do list in one undoable step. Opened from the To-do dock, the Workspace
toolbar and the Research Walkthrough (``open_start_plan``).

**Save as template** shows what the selected to-dos become: what is kept (structure,
titles, notes, groups, buttons) and what is dropped (links to sources or entities, live
cards), before saving it to ``~/.papyrus_data/todo_templates`` for every project.

Both read and write through ``todo_template_service`` off the Qt thread and open through
DialogManager.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.icons import with_icon
from gui.utils.window_fit import fit_to_screen

SERVICE = "todo_template_service"
ORIGIN_BADGE = {"builtin": "Built-in", "user": "Yours"}
ROLE_ID = Qt.ItemDataRole.UserRole


def _fill_tree(tree: QTreeWidget, nodes: List[Dict[str, Any]], root: str = "") -> None:
    tree.clear()
    parent = tree.invisibleRootItem()
    if root:
        parent = with_icon(QTreeWidgetItem(tree, [f"{root}"]), "todo")
    def add(container, items):
        for node in items:
            extras = [word for key, word in (("command", "opens the tool"), ("guide", "Show me")) if node.get(key)]
            entry = with_icon(QTreeWidgetItem(container, [node["title"] + (f"  ({', '.join(extras)})" if extras else "")]), "todo")
            add(entry, node.get("children") or [])
    add(parent, nodes)
    tree.expandToDepth(1)


def _notify(app_context, message: str, level: str = "info", **options) -> None:
    service = getattr(app_context, "notification_service", None)
    if service is not None:
        service.notify(message, level, **options)


class StartPlanDialog(QDialog):
    def __init__(self, app_context, parent: Optional[QWidget] = None, template_id: str = "") -> None:
        super().__init__(parent)
        self.ctx = app_context
        self.setWindowTitle("Start a research plan")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(760, 520)
        self.templates: List[Dict[str, Any]] = []
        self.wanted = template_id
        self.blank_edits: Dict[str, QLineEdit] = {}
        self.runner = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self.runner.completed.connect(self._done)
        self.runner.failed.connect(self._failed)
        self._build()
        self.reload()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel("Choose a plan, answer its blanks, and it is added to your To-do list as steps with "
                       "sub-steps. Buttons open the right tool; Show me highlights where to work.", self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.list = QListWidget(splitter)
        self.list.currentRowChanged.connect(self._chosen)
        right = QWidget(splitter)
        side = QVBoxLayout(right)
        side.setContentsMargins(0, 0, 0, 0)
        self.description = QLabel(right)
        self.description.setWordWrap(True)
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.form = QFormLayout()
        self.preview = QTreeWidget(right)
        self.preview.setHeaderHidden(True)
        side.addWidget(self.description)
        side.addLayout(self.form)
        side.addWidget(self.preview, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.delete_button = QPushButton("Delete this template", self)
        self.delete_button.setToolTip("Delete one of your own templates (built-in ones stay).")
        self.delete_button.clicked.connect(self._delete)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        self.add_button = with_icon(QPushButton("Add to my To-do list", self), "todo")
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(self.apply)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        row.addWidget(self.add_button)
        row.addWidget(cancel)
        layout.addLayout(row)

    # ---------------------------------------------------------------- data
    def reload(self) -> None:
        self.status.setText("Loading templates…")
        if not self.runner.start("templates"):
            self.status.setText("Open a project first: plans are added to the project's To-do list.")

    def _done(self, operation: str) -> None:
        result = self.runner.result
        if operation == "templates":
            self._show_templates(result or [])
        elif operation == "apply_template":
            self._applied(result or {})
        elif operation == "delete_template":
            self.wanted = ""
            self.reload()

    def _failed(self, error: str) -> None:
        self.status.setText(str(error))
        self.add_button.setEnabled(True)

    def _show_templates(self, templates: List[Dict[str, Any]]) -> None:
        self.templates = templates
        self.status.setText("")
        self.list.clear()
        for template in templates:
            badge = ORIGIN_BADGE.get(template["origin"], "Plugin")
            entry = QListWidgetItem(f"{template['name']}  ·  {badge}")
            entry.setData(ROLE_ID, template["id"])
            entry.setToolTip(template.get("description") or "")
            self.list.addItem(entry)
        index = next((i for i, t in enumerate(templates) if t["id"] == self.wanted), 0)
        if templates:
            self.list.setCurrentRow(index)

    def current(self) -> Optional[Dict[str, Any]]:
        row = self.list.currentRow()
        return self.templates[row] if 0 <= row < len(self.templates) else None

    def _chosen(self, _row: int) -> None:
        template = self.current() or {}
        self.description.setText(template.get("description") or "")
        while self.form.rowCount():
            self.form.removeRow(0)
        self.blank_edits = {}
        for blank in template.get("blanks") or []:
            edit = QLineEdit(self)
            edit.setPlaceholderText(blank.get("placeholder") or "")
            edit.setText(blank.get("default") or "")
            self.form.addRow(blank.get("label") or blank["key"], edit)
            self.blank_edits[blank["key"]] = edit
        _fill_tree(self.preview, template.get("items") or [], template.get("root") or "")
        self.delete_button.setVisible(template.get("origin") == "user")
        self.add_button.setEnabled(bool(template) and not template.get("error"))

    def values(self) -> Dict[str, str]:
        return {key: edit.text().strip() for key, edit in self.blank_edits.items()}

    # -------------------------------------------------------------- actions
    def apply(self) -> None:
        template = self.current()
        if not template:
            return
        self.add_button.setEnabled(False)
        self.status.setText("Adding…")
        self.runner.start("apply_template", template_id=template["id"], values=self.values())

    def _applied(self, result: Dict[str, Any]) -> None:
        from core.services.notifications import NotificationAction
        from gui.components.todo_add import SHOW, UNDO
        count = sum(1 for r in result.get("results") or [] if r.get("status") == "added")
        actions = [NotificationAction("Show", SHOW, {"list_id": result.get("list_id", ""),
                                                     "item_id": result.get("item_id", "")})]
        if result.get("undo_token"):
            actions.append(NotificationAction("Undo", UNDO, {"token": result["undo_token"]}))
        _notify(self.ctx, f"Added the plan “{result.get('template_name', '')}” to your To-do list"
                          f"{'' if count == 1 else f' ({count} items)'}.", "success",
                key="todo.plan_added", cooldown=0.5, action=actions[0], extra_actions=tuple(actions[1:]))
        from gui.components.todo_add import show_item
        show_item(self.ctx, result.get("list_id", ""), result.get("item_id", ""))
        self.accept()

    def _delete(self) -> None:
        template = self.current()
        if template and template.get("origin") == "user":
            self.runner.start("delete_template", template_id=template["id"])

    def closeEvent(self, event) -> None:
        self.runner.shutdown()
        super().closeEvent(event)


class SaveTemplateDialog(QDialog):
    def __init__(self, app_context, item_ids: List[str], list_id: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx, self.item_ids, self.list_id = app_context, list(item_ids), list_id
        self.setWindowTitle("Save as template")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(560, 480)
        self.runner = ArtifactTaskRunner(app_context, self, service_name=SERVICE)
        self.runner.completed.connect(self._done)
        self.runner.failed.connect(lambda error: self.status.setText(str(error)))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name, self.note = QLineEdit(self), QPlainTextEdit(self)
        self.name.setPlaceholderText("e.g. Chapter evidence plan")
        self.note.setFixedHeight(60)
        form.addRow("Name", self.name)
        form.addRow("Description", self.note)
        layout.addLayout(form)
        layout.addWidget(QLabel("The template keeps:", self))
        self.preview = QTreeWidget(self)
        self.preview.setHeaderHidden(True)
        layout.addWidget(self.preview, 1)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setEnabled(False)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.runner.start("preview_save", item_ids=self.item_ids, list_id=self.list_id)

    def _done(self, operation: str) -> None:
        result = self.runner.result or {}
        if operation == "preview_save":
            _fill_tree(self.preview, result.get("items") or [])
            dropped = result.get("dropped") or []
            lines = [f"• “{d['title']}”: {d['what']}" for d in dropped[:8]] + (["…"] if len(dropped) > 8 else [])
            self.status.setText("Templates work in any project, so these are left out:\n" + "\n".join(lines)
                                if dropped else "Nothing project-specific is left out.")
            self.save_button.setEnabled(True)
            if not self.name.text():
                self.name.setText((result.get("items") or [{}])[0].get("title", "")[:80])
        elif operation == "save_template":
            _notify(self.ctx, f"Saved the template “{result.get('name', '')}”. Use it from Start a research plan; "
                              "export it with Settings → Import/Export.", "success", key="todo.template_saved")
            self.accept()

    def save(self) -> None:
        if not self.name.text().strip():
            self.status.setText("Give the template a name.")
            return
        self.save_button.setEnabled(False)
        self.runner.start("save_template", name=self.name.text().strip(), item_ids=self.item_ids,
                          list_id=self.list_id, description=self.note.toPlainText().strip())

    def closeEvent(self, event) -> None:
        self.runner.shutdown()
        super().closeEvent(event)


def open_start_plan(app_context, parent: Optional[QWidget] = None, template_id: str = "") -> Optional[QDialog]:
    """Open "Start a research plan" (one at a time); ``template_id`` preselects a template."""
    if getattr(app_context, SERVICE, None) is None:
        _notify(app_context, "Research plans need the To-do list, which is not available.", "warning")
        return None
    manager = getattr(app_context, "dialog_manager", None)
    factory = lambda: StartPlanDialog(app_context, parent, template_id)  # noqa: E731
    if manager is None:
        dialog = factory()
        fit_to_screen(dialog).show()
        return dialog
    return manager.show(StartPlanDialog, key="todo.start_plan", singleton=True, factory=factory)


def open_save_template(app_context, item_ids: List[str], list_id: str = "", parent=None) -> Optional[QDialog]:
    if not item_ids:
        _notify(app_context, "Select the to-dos to save as a template first.", "info", key="todo.template.none")
        return None
    manager = getattr(app_context, "dialog_manager", None)
    factory = lambda: SaveTemplateDialog(app_context, item_ids, list_id, parent)  # noqa: E731
    if manager is None:
        dialog = factory()
        fit_to_screen(dialog).show()
        return dialog
    return manager.show(SaveTemplateDialog, key="todo.save_template", singleton=True, factory=factory)


__all__ = ["SaveTemplateDialog", "StartPlanDialog", "open_save_template", "open_start_plan"]
