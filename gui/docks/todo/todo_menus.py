"""Menus of the To-do dock: the ⋯ header menu (built and bound once) and row context menus.

Header actions bind once through ``bind_artifact_action``; checkable entries only refresh
their tick on ``aboutToShow``. Row menus are rebuilt per right-click from the clicked row
and run the dock's commands; their shortcuts are the dock's bound KeySpecs.
"""
from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu

from gui.components.artifact_actions import bind_artifact_action
from gui.components.todo_links import can_open, open_item
from gui.docks.todo.todo_model import ROLE_DATA, ROLE_ID, ROLE_KIND

MOUNT = "toolbar:todo"
STATUS_MENU = (("todo", "☐ To do"), ("ongoing", "▶ Ongoing"), ("waiting", "⏸ Waiting on…"),
               ("done", "☑ Done"), ("dropped", "☒ Dropped"))
PRIORITY_MENU = ((0, "No priority"), (1, "! Important"), (2, "!! Urgent"))


class TodoMenus:
    def __init__(self, dock) -> None:
        self.dock = dock
        menu = dock.header.menu
        for identity, label, method in (
                ("todo.start_plan", "Start a research plan…", self.start_plan),
                ("todo.save_template", "Save selected as template…", self.save_template),
                (None, None, None),
                ("todo.new_list", "New list…", self.new_list),
                ("todo.rename_list", "Rename list…", self.rename_list),
                ("todo.archive_list", "Archive list", self.archive_list),
                ("todo.delete_list", "Delete list", self.delete_list),
                (None, None, None),
                ("todo.new_group", "New group…", self.new_group)):
            if identity is None:
                menu.addSeparator()
                continue
            action = menu.addAction(label)
            action.triggered.connect(method)
            bind_artifact_action(dock.ctx, dock, identity, label, method, MOUNT, action)
        self.show_empty = self._check(menu, "Show empty groups", self._toggle_empty)
        self.hide_done = self._check(menu, "Hide done to-dos", lambda on: dock.set_hide_done(on))
        self.auto_parent = self._check(menu, "Tick a parent when its last step is ticked", self._toggle_auto)
        menu.addSeparator()
        for identity, label, method in (("todo.copy_markdown", "Copy list as Markdown", self.copy_markdown),
                                        ("todo.import_to_find", "Import the “To find” scratchpad", self.import_pad),
                                        ("todo.undo", "Undo last change", dock.undo)):
            action = menu.addAction(label)
            action.triggered.connect(method)
            if identity != "todo.undo":
                bind_artifact_action(dock.ctx, dock, identity, label, method, MOUNT, action)
        menu.aboutToShow.connect(self._refresh_checks)

    @staticmethod
    def _check(menu: QMenu, label: str, slot) -> QAction:
        action = menu.addAction(label)
        action.setCheckable(True)
        action.toggled.connect(slot)
        return action

    def _settings(self) -> Dict[str, Any]:
        return (self.dock.tree.get("list") or {}).get("settings") or {}

    def _refresh_checks(self) -> None:
        settings = self._settings()
        for action, value in ((self.show_empty, not settings.get("hide_empty_groups", True)),
                              (self.hide_done, self.dock.hide_done),
                              (self.auto_parent, bool(settings.get("auto_complete_parents")))):
            action.blockSignals(True)
            action.setChecked(value)
            action.blockSignals(False)

    # ------------------------------------------------------------ list menu
    def start_plan(self) -> None:
        from gui.components.todo_plan_dialog import open_start_plan
        open_start_plan(self.dock.ctx, self.dock)

    def save_template(self) -> None:
        from gui.components.todo_plan_dialog import open_save_template
        open_save_template(self.dock.ctx, self.dock.selected_ids(), self.dock.list_id, self.dock)

    def new_list(self) -> None:
        def create(title: str) -> None:
            self.dock.write("create_list", lambda row: row and self.dock.choose_list(row["list_id"]), title=title)
        self.dock.header.prompt.ask("Name of the new list:", create, ok="Create")

    def rename_list(self) -> None:
        title = (self.dock.tree.get("list") or {}).get("title", "")
        self.dock.header.prompt.ask("Rename this list:", lambda t: self.dock.write(
            "rename_list", list_id=self.dock.list_id, title=t), text=title, ok="Rename")

    def archive_list(self) -> None:
        from gui.docks.todo.todo_notices import announce_undo
        self.dock.write("archive_list", lambda r: (announce_undo(self.dock.ctx, r, "List archived."),
                                                    self.dock.reload()), list_id=self.dock.list_id)

    def delete_list(self) -> None:
        from gui.docks.todo.todo_notices import announce_undo
        self.dock.write("delete_list", lambda r: (announce_undo(self.dock.ctx, r, "List deleted."),
                                                   self.dock.reload()), list_id=self.dock.list_id)

    def new_group(self) -> None:
        self.dock.header.prompt.ask("Name of the new group:", lambda t: self.dock.write(
            "create_group", list_id=self.dock.list_id, title=t), ok="Create")

    def _toggle_empty(self, on: bool) -> None:
        self.dock.write("update_list_settings", list_id=self.dock.list_id, hide_empty_groups=not on)

    def _toggle_auto(self, on: bool) -> None:
        self.dock.write("update_list_settings", list_id=self.dock.list_id, auto_complete_parents=on)

    def copy_markdown(self) -> None:
        def copied(text: Any) -> None:
            QApplication.clipboard().setText(str(text or ""))
            service = getattr(self.dock.ctx, "notification_service", None)
            if service is not None:
                service.notify("List copied as Markdown.", "success", key="todo.copied")
        self.dock.reads.read("export_markdown", copied, list_id=self.dock.list_id)

    def import_pad(self) -> None:
        from gui.components.todo_add import IMPORT_TO_FIND
        service = getattr(self.dock.ctx, "notification_service", None)
        from core.services.notifications import NotificationAction
        if service is not None:
            service.run_action(NotificationAction("Import", IMPORT_TO_FIND, {}))

    # ------------------------------------------------------------- row menus
    def show_for(self, pos) -> None:
        index = self.dock.view_widget.indexAt(pos)
        if not index.isValid():
            return
        menu = QMenu(self.dock)
        if index.data(ROLE_KIND) == "group":
            self._group_menu(menu, index.data(ROLE_DATA) or {})
        elif index.data(ROLE_KIND) == "item":
            self._item_menu(menu, self.dock.selected_rows() or [index.data(ROLE_DATA)])
        else:
            return
        menu.exec(self.dock.view_widget.viewport().mapToGlobal(pos))

    def _item_menu(self, menu: QMenu, rows: List[Dict[str, Any]]) -> None:
        dock, ids = self.dock, [r["item_id"] for r in rows]
        status = menu.addMenu("Status")
        for key, label in STATUS_MENU:
            status.addAction(label).triggered.connect(lambda _c=False, k=key: self._status(ids, k))
        priority = menu.addMenu("Priority")
        for value, label in PRIORITY_MENU:
            priority.addAction(label).triggered.connect(
                lambda _c=False, v=value: [dock.write("update_item", item_id=i, priority=v) for i in ids])
        menu.addAction("Save as template…").triggered.connect(self.save_template)
        if len(rows) == 1:
            row = rows[0]
            menu.addAction("Split into steps…").triggered.connect(lambda: self.split(row))
            menu.addAction("Focus on this").triggered.connect(dock.focus_selected)
            if can_open(row):
                menu.addAction("↗ Open").triggered.connect(lambda: open_item(dock.ctx, row, dock))
        self._move_menu(menu.addMenu("Move to group"), ids)
        lists = [l for l in getattr(dock, "lists", []) if l["list_id"] != dock.list_id]
        if lists:
            to_list = menu.addMenu("Move to list")
            for lst in lists:
                to_list.addAction(lst["title"]).triggered.connect(
                    lambda _c=False, l=lst["list_id"]: [dock.write("move", item_id=i, list_id=l, group_id=None,
                                                                   parent_id=None) for i in ids])
        menu.addSeparator()
        for label, method in (("Indent", lambda: dock._each("indent")), ("Outdent", lambda: dock._each("outdent")),
                              ("Move up", lambda: dock._shift(-1)), ("Move down", lambda: dock._shift(1))):
            menu.addAction(label).triggered.connect(method)
        menu.addSeparator()
        menu.addAction("Delete").triggered.connect(dock.delete_selected)

    def _move_menu(self, menu: QMenu, ids: List[str]) -> None:
        menu.addAction("Top of list (no group)").triggered.connect(
            lambda: [self.dock.write("move", item_id=i, group_id=None, parent_id=None) for i in ids])
        for group in self.dock.tree.get("groups") or []:
            label = f"{group.get('icon') or ''} {group['title']}".strip()
            menu.addAction(label).triggered.connect(
                lambda _c=False, g=group["group_id"]: [self.dock.write("move", item_id=i, group_id=g, parent_id=None)
                                                       for i in ids])

    def _group_menu(self, menu: QMenu, group: Dict[str, Any]) -> None:
        dock, group_id = self.dock, group.get("group_id")
        menu.addAction("Rename group…").triggered.connect(lambda: dock.header.prompt.ask(
            "Rename this group:", lambda t: dock.write("update_group", group_id=group_id, title=t),
            text=group.get("title", ""), ok="Rename"))
        groups = [g["group_id"] for g in dock.tree.get("groups") or []]
        position = groups.index(group_id) if group_id in groups else 0
        menu.addAction("Move group up").triggered.connect(
            lambda: dock.write("move_group", group_id=group_id, index=max(0, position - 1)))
        menu.addAction("Move group down").triggered.connect(
            lambda: dock.write("move_group", group_id=group_id, index=position + 1))
        menu.addSeparator()
        from gui.docks.todo.todo_notices import announce_undo
        menu.addAction("Delete group (keep its to-dos)").triggered.connect(lambda: dock.write(
            "delete_group", lambda r: announce_undo(dock.ctx, r, "Group deleted; its to-dos moved to the top."),
            group_id=group_id))

    def _status(self, ids: List[str], status: str) -> None:
        if status == "waiting":
            self.dock.header.prompt.ask("Waiting on what?", lambda reason: self.dock.set_status(ids, "waiting", reason),
                                        ok="Set")
        else:
            self.dock.set_status(ids, status)

    def split(self, row: Dict[str, Any]) -> None:
        self.dock.header.prompt.ask(f"Steps for “{row['title'][:40]}”, one per line:", lambda text: self.dock.write(
            "split", item_id=row["item_id"], lines=[l for l in text.splitlines() if l.strip()]),
            multiline=True, ok="Add steps")
