"""The To-do dock: lists, collapsible groups, nested to-dos, statuses, Now / For this source / Focus.

Reads run off Qt on the dock's own runner (latest wins); writes go through the app-wide
queue in ``todo_commands.shared_commands`` so adds from other docks and edits here never
race. The dock reloads after ``EventBus.todo_changed`` (debounced) and keeps selection,
expansion and focus by item id. Constructor takes ``AppContext`` only.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QModelIndex, QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QLineEdit, QSplitter, QTreeView, QVBoxLayout, QWidget,
)

from core.models.todo_models import CLOSED_STATUSES
from gui.components.artifact_actions import bind_artifact_action
from gui.components.todo_commands import TodoCommands, shared_commands
from gui.components.todo_links import can_open, open_item
from gui.components.todo_widgets import build_widget
from gui.docks.todo.todo_delegate import TodoDelegate
from gui.docks.todo.todo_detail import TodoDetail
from gui.docks.todo.todo_header import PlanPrompt, TodoHeader
from gui.docks.todo.todo_menus import TodoMenus
from gui.docks.todo.todo_model import ROLE_DATA, ROLE_ID, ROLE_KIND, TodoTreeModel

RELOAD_MS = 120
MOUNT = "toolbar:todo"
SETTINGS_HIDE_DONE = "todo/hide_done"
QUICK_ADD_HINT = "Add a to-do and press Enter (paste several lines for several)"


class TodoWidget(QWidget):
    def __init__(self, app_context, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx = app_context
        self.view, self.list_id, self.focus_id, self.source_path = "outline", "", "", ""
        self.tree: Dict[str, Any] = {}
        self.collapsed: Set[str] = set()
        self._pending_reveal = ""
        self.hide_done = QSettings().value(SETTINGS_HIDE_DONE, False, type=bool)
        self.reads = TodoCommands(app_context, self)
        self.writes = shared_commands(app_context)
        self._reload_timer = QTimer(self, singleShot=True, interval=RELOAD_MS, timeout=self.reload)
        self._build()
        self.menus = TodoMenus(self)
        self._bind_keys()
        self._connections: List = []
        bus = getattr(app_context, "bus", None)
        for name, slot in (("todo_changed", self._on_changed), ("source_switched", self._on_source),
                           ("project_loaded", self._on_project), ("project_clearing_started", self._on_clearing)):
            signal = getattr(bus, name, None)
            if signal is not None:
                signal.connect(slot)
                self._connections.append((signal, slot))
        self.reload()

    # ----------------------------------------------------------------- build
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.header = TodoHeader(self)
        self.header.list_chosen.connect(self.choose_list)
        self.header.view_chosen.connect(self.set_view)
        self.header.filters_changed.connect(self._rebuild)
        self.header.unfocus_requested.connect(self.unfocus)
        layout.addWidget(self.header)
        self.quick = QLineEdit(self)
        self.quick.setPlaceholderText(QUICK_ADD_HINT)
        self.quick.returnPressed.connect(self._quick_add)
        layout.addWidget(self.quick)
        self.empty = PlanPrompt(lambda: self.menus.start_plan(), self)
        layout.addWidget(self.empty)
        self.model = TodoTreeModel(self)
        self.model.move_requested.connect(self._move_requested)
        self.view_widget = QTreeView(self)
        self.view_widget.setModel(self.model)
        self.view_widget.setHeaderHidden(True)
        self.view_widget.setUniformRowHeights(True)
        self.view_widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view_widget.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.view_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.view_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view_widget.customContextMenuRequested.connect(lambda pos: self.menus.show_for(pos))
        self.view_widget.doubleClicked.connect(self._double_clicked)
        self.view_widget.expanded.connect(lambda i: self._expansion(i, True))
        self.view_widget.collapsed.connect(lambda i: self._expansion(i, False))
        self.delegate = TodoDelegate(self.view_widget)
        self.delegate.toggle_requested.connect(self.toggle_item)
        self.view_widget.setItemDelegate(self.delegate)
        self.view_widget.selectionModel().currentChanged.connect(lambda *_: self._show_detail())
        self.detail = TodoDetail(self)
        self.detail.edit_requested.connect(lambda item_id, fields: self.write("update_item", item_id=item_id, **fields))
        self.detail.status_requested.connect(lambda item_id, status, reason: self.set_status([item_id], status, reason))
        self.detail.confirm_suggestion.connect(lambda item_id: self.set_status([item_id], "done"))
        self.detail.dismiss_suggestion.connect(lambda item_id: self.write("dismiss_suggestion", item_ids=[item_id]))
        self.detail.jump_requested.connect(lambda item: open_item(self.ctx, item, self))
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.addWidget(self.view_widget)
        splitter.addWidget(self.detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

    def _bind_keys(self) -> None:
        tree = self.view_widget
        for identity, label, callback in (
                ("todo.toggle_done", "Tick or Untick To-do", self.toggle_selected),
                ("todo.indent", "Indent To-do", lambda: self._each("indent")),
                ("todo.outdent", "Outdent To-do", lambda: self._each("outdent")),
                ("todo.move_up", "Move To-do Up", lambda: self._shift(-1)),
                ("todo.move_down", "Move To-do Down", lambda: self._shift(1)),
                ("todo.delete", "Delete To-do", self.delete_selected),
                ("todo.paste_steps", "Paste Lines as Steps", self.paste_steps),
                ("todo.set_ongoing", "Mark To-do Ongoing", lambda: self.set_status(self.selected_ids(), "ongoing")),
                ("todo.set_waiting", "Mark To-do Waiting", lambda: self.menus._status(self.selected_ids(), "waiting")),
                ("todo.set_dropped", "Drop To-do", lambda: self.set_status(self.selected_ids(), "dropped")),
                ("todo.split", "Split To-do into Steps", self._split_selected),
                ("todo.open_link", "Open What a To-do Is About", self._open_selected)):
            self._bind(tree, identity, label, callback)
        for identity, label, callback in (
                ("todo.new_item", "New To-do", self.quick.setFocus),
                ("todo.undo", "Undo To-do Change", self.undo),
                ("todo.focus", "Focus on To-do", self.focus_selected),
                ("todo.unfocus", "Back to Whole List", self.unfocus),
                ("todo.view_outline", "To-do Outline View", lambda: self.set_view("outline")),
                ("todo.view_now", "To-do Now View", lambda: self.set_view("now")),
                ("todo.view_source", "To-dos for This Source", lambda: self.set_view("source"))):
            self._bind(self, identity, label, callback)

    def _bind(self, owner, identity, label, callback) -> None:
        holder = _Callback(callback, owner)          # bind_artifact_action keeps a weak method
        self._holders = getattr(self, "_holders", []) + [holder]
        bind_artifact_action(self.ctx, owner, identity, label, holder.run, MOUNT)

    # ----------------------------------------------------------------- reads
    def reload(self) -> None:
        if not self.reads.available:
            return
        self.reads.read("lists", self._lists_loaded)

    def _lists_loaded(self, lists: Any) -> None:
        self.lists = lists or []
        self.reads.read("active_list_id", self._active_loaded)

    def _active_loaded(self, active: Any) -> None:
        self.list_id = active or ""
        self.header.set_lists(self.lists, self.list_id)
        if self.view == "now":
            self.reads.read("now_view", self._flat_loaded, list_id=self.list_id)
        elif self.view == "source":
            self.reads.read("for_source", self._flat_loaded, path=self.source_path)
        else:
            self.reads.read("tree", self._tree_loaded, list_id=self.list_id)

    def _tree_loaded(self, tree: Any) -> None:
        self.tree = tree or {}
        if not getattr(self, "_offer_checked", False):
            self._offer_checked = True                # the old "To find" pad: offered once per project
            from gui.docks.todo.todo_notices import offer_to_find_import
            self.writes.write("scratchpad_import_offer", lambda n: offer_to_find_import(self.ctx, int(n or 0)))
        self.flat_rows = None
        self.header.set_tags([t for i in self.tree.get("items", []) for t in i.get("tags") or []])
        self._rebuild()

    def _flat_loaded(self, rows: Any) -> None:
        self.flat_rows = list(rows or [])
        self.header.set_tags([t for i in self.flat_rows for t in i.get("tags") or []])
        self._rebuild()

    def _rebuild(self) -> None:
        selected = self.selected_ids()
        filters = self.header.filters()
        if self.view == "outline" or getattr(self, "flat_rows", None) is None:
            settings = (self.tree.get("list") or {}).get("settings") or {}
            self.model.build_outline(self.tree, filters, focus_id=self.focus_id,
                                     show_empty=not settings.get("hide_empty_groups", True), hide_done=self.hide_done)
        else:
            self.model.build_flat(self.flat_rows, filters)
        self._restore_expansion()
        self._select(([self._pending_reveal] if self._pending_reveal else []) or selected)
        self._pending_reveal = ""
        self.header.show_focus(self._focus_title())
        self.empty.setVisible(self.view == "outline" and bool(self.tree.get("list")) and not self.tree.get("items"))
        self._show_detail()

    def _restore_expansion(self) -> None:
        def walk(parent):
            for row in range(self.model.rowCount(parent)):
                index = self.model.index(row, 0, parent)
                kind, key = index.data(ROLE_KIND), index.data(ROLE_ID)
                if kind == "group":
                    expand = not (index.data(ROLE_DATA) or {}).get("collapsed")
                elif kind == "fold":
                    expand = False
                else:
                    expand = key not in self.collapsed
                self.view_widget.setExpanded(index, expand)
                walk(index)
        self.view_widget.blockSignals(True)
        walk(QModelIndex())
        self.view_widget.blockSignals(False)

    # ------------------------------------------------------------- selection
    def selected_rows(self) -> List[Dict[str, Any]]:
        indexes = self.view_widget.selectionModel().selectedIndexes()
        return [i.data(ROLE_DATA) for i in indexes if i.data(ROLE_KIND) == "item"]

    def selected_ids(self) -> List[str]:
        return [row["item_id"] for row in self.selected_rows()]

    def current_index(self):
        return self.view_widget.currentIndex()

    def _select(self, ids: List[str]) -> None:
        wanted = set(ids)
        if not wanted:
            return
        selection = self.view_widget.selectionModel()
        first = None
        for index in self._iter_indexes():
            if index.data(ROLE_ID) in wanted and index.data(ROLE_KIND) == "item":
                parent = index.parent()
                while parent.isValid():
                    self.view_widget.setExpanded(parent, True)
                    parent = parent.parent()
                selection.select(index, selection.SelectionFlag.Select)
                first = first or index
        if first is not None:
            selection.setCurrentIndex(first, selection.SelectionFlag.NoUpdate)
            self.view_widget.scrollTo(first)

    def _iter_indexes(self):
        stack = [self.model.index(r, 0) for r in range(self.model.rowCount())]
        while stack:
            index = stack.pop(0)
            yield index
            stack.extend(self.model.index(r, 0, index) for r in range(self.model.rowCount(index)))

    def _show_detail(self) -> None:
        index = self.current_index()
        row = index.data(ROLE_DATA) if index.isValid() and index.data(ROLE_KIND) == "item" else None
        self.detail.show_item(dict(row) if row else None, can_open(row or {}),
                              live=lambda item, parent: build_widget(self.ctx, item, parent))

    # ---------------------------------------------------------------- writes
    def write(self, operation: str, callback=None, **arguments) -> None:
        self.writes.write(operation, callback, **arguments)

    def set_status(self, item_ids: List[str], status: str, reason: str = "", cascade: bool = False) -> None:
        if not item_ids:
            return
        self.write("set_status", self._status_done, item_ids=item_ids, status=status, reason=reason, cascade=cascade)

    def _status_done(self, result: Any) -> None:
        from gui.docks.todo.todo_notices import offer_parents
        offer_parents(self.ctx, self, result or {})

    def toggle_item(self, item_id: str) -> None:
        row = self._row(item_id)
        if row is None:
            return
        if row["status"] in CLOSED_STATUSES:
            self.set_status([item_id], "todo")
            return
        from gui.docks.todo.todo_notices import close_with_children
        close_with_children(self, row)

    def toggle_selected(self) -> None:
        rows = self.selected_rows()
        if len(rows) == 1:
            self.toggle_item(rows[0]["item_id"])
        elif rows:
            status = "todo" if all(r["status"] == "done" for r in rows) else "done"
            self.set_status([r["item_id"] for r in rows], status)

    def _split_selected(self) -> None:
        rows = self.selected_rows()
        if rows:
            self.menus.split(rows[0])

    def _open_selected(self) -> None:
        rows = self.selected_rows()
        if rows and can_open(rows[0]):
            open_item(self.ctx, rows[0], self)

    def _each(self, operation: str) -> None:
        for item_id in self.selected_ids():
            self.write(operation, item_id=item_id)

    def _shift(self, step: int) -> None:
        ids = self.selected_ids()
        for item_id in (reversed(ids) if step > 0 else ids):
            self.write("shift", item_id=item_id, step=step)

    def delete_selected(self) -> None:
        ids = self.selected_ids()
        if ids:
            from gui.docks.todo.todo_notices import announce_undo
            self.write("delete_items", lambda r: announce_undo(self.ctx, r, f"Deleted {len(ids)} to-do(s)."),
                       item_ids=ids)

    def undo(self) -> None:
        from gui.docks.todo.todo_notices import announce_undone
        self.write("undo", lambda result: announce_undone(self.ctx, result))

    def paste_steps(self) -> None:
        lines = [line for line in QApplication.clipboard().text().splitlines() if line.strip()]
        rows = self.selected_rows()
        if not lines:
            return
        if rows and len(lines) > 1:
            self.write("split", item_id=rows[0]["item_id"], lines=lines)
        else:
            for line in lines:
                self._create(line)

    def _quick_add(self) -> None:
        text = self.quick.text()
        self.quick.clear()
        lines = [line for line in text.splitlines() if line.strip()] or ([text] if text.strip() else [])
        for line in lines:
            self._create(line)

    def _create(self, title: str) -> None:
        index = self.current_index()
        kind = index.data(ROLE_KIND) if index.isValid() else None
        arguments = {"title": title.strip().lstrip("-*☐ ").strip(), "list_id": self.list_id}
        if kind == "group":
            arguments["group_id"] = index.data(ROLE_ID)
        elif kind == "item":
            arguments["after_id"] = index.data(ROLE_ID)
        elif self.focus_id:
            arguments["parent_id"] = self.focus_id
        if arguments["title"]:
            self.write("create_item", lambda r: r and self._reveal_later(r.get("item_id", "")), **arguments)

    def _move_requested(self, target: Dict[str, Any]) -> None:
        if target.get("kind") == "group":
            self.write("move_group", group_id=target["id"], index=target["index"])
            return
        arguments = {"item_id": target["id"], "index": target.get("index")}
        if "group_id" in target:
            arguments["group_id"] = target["group_id"]
        arguments["parent_id"] = target.get("parent_id")
        self.write("move", **arguments)

    # ------------------------------------------------------------ navigation
    def choose_list(self, list_id: str) -> None:
        self.focus_id = ""
        self.write("set_active_list", lambda _r: self.reload(), list_id=list_id)

    def set_view(self, view: str) -> None:
        self.view = view
        self.focus_id = "" if view != "outline" else self.focus_id
        self.header.set_view(view)
        self.reload()

    def focus_selected(self) -> None:
        rows = self.selected_rows()
        if rows and self.view == "outline":
            self.focus_id = rows[0]["item_id"]
            self._rebuild()

    def unfocus(self) -> None:
        if self.focus_id:
            self._pending_reveal, self.focus_id = self.focus_id, ""
            self._rebuild()

    def reveal(self, list_id: str, item_id: str) -> None:
        """Show ``item_id`` (from a toast's Show): switch to its list and highlight it."""
        self.focus_id, self._pending_reveal = "", item_id
        if self.view != "outline":
            self.view = "outline"
            self.header.set_view("outline")
        if list_id and list_id != self.list_id:
            self.write("set_active_list", lambda _r: self.reload(), list_id=list_id)
        else:
            self.reload()
        self.view_widget.setFocus()

    def _reveal_later(self, item_id: str) -> None:
        self._pending_reveal = item_id

    def _focus_title(self) -> str:
        row = self._row(self.focus_id) if self.focus_id else None
        return row["title"] if row else ""

    def _row(self, item_id: str) -> Optional[Dict[str, Any]]:
        for row in self.tree.get("items", []) + list(getattr(self, "flat_rows", None) or []):
            if row["item_id"] == item_id:
                return row
        return None

    def _double_clicked(self, index) -> None:
        row = index.data(ROLE_DATA) if index.data(ROLE_KIND) == "item" else None
        if row and can_open(row):
            open_item(self.ctx, row, self)
        elif row:
            self.detail.title.setFocus()

    def _expansion(self, index, expanded: bool) -> None:
        kind, key = index.data(ROLE_KIND), index.data(ROLE_ID)
        if kind == "group":
            if bool((index.data(ROLE_DATA) or {}).get("collapsed")) == (not expanded):
                return
            self.write("update_group", group_id=key, collapsed=not expanded)
        elif kind == "item":
            (self.collapsed.discard if expanded else self.collapsed.add)(key)

    def set_hide_done(self, hide: bool) -> None:
        self.hide_done = bool(hide)
        QSettings().setValue(SETTINGS_HIDE_DONE, self.hide_done)
        self._rebuild()

    # ------------------------------------------------------------- lifecycle
    def _on_changed(self, *_args) -> None:
        self._reload_timer.start()

    def _on_source(self, _event, payload) -> None:
        self.source_path = getattr(payload, "path", "") or ""
        if self.view == "source":
            self._reload_timer.start()

    def _on_project(self, *_args) -> None:
        self.focus_id, self.collapsed, self.tree, self.flat_rows = "", set(), {}, None
        self._offer_checked = False
        self._reload_timer.start()

    def _on_clearing(self, *_args) -> None:
        self.detail.flush()
        self.model.clear()
        self.detail.show_item(None)

    def save_state(self) -> None:
        self.detail.flush()

    def shutdown(self) -> None:
        self.detail.flush()
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections = []
        self.reads.shutdown()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)


class _Callback:
    """A strong holder so ``bind_artifact_action`` (weak method) can call a lambda."""

    def __init__(self, callback, owner) -> None:
        self.callback, self.owner = callback, owner

    def run(self) -> None:
        self.callback()
