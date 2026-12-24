"""Tree model for the To-do dock: group headers, nested items, folded "Done (n)" rows.

Built from ``TodoService.tree`` / ``now_view`` / ``for_source`` dicts; it never writes.
Dropping rows emits ``move_requested`` (the service moves them, the dock reloads) and
returns False so Qt never rearranges rows on its own.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Set

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel

from core.models.todo_models import CLOSED_STATUSES, OPEN_STATUSES

ROLE_KIND = Qt.ItemDataRole.UserRole + 1     # "group" | "item" | "fold"
ROLE_ID = Qt.ItemDataRole.UserRole + 2
ROLE_DATA = Qt.ItemDataRole.UserRole + 3     # the row dict
ROLE_PROGRESS = Qt.ItemDataRole.UserRole + 4  # (done, total) of descendants, or None
ROLE_FLAT = Qt.ItemDataRole.UserRole + 5     # shown in a flat view (draw the group pill)
MIME = "application/x-papyrus-todo"
UNGROUPED = ""


def matches(item: Dict[str, Any], filters: Dict[str, Any]) -> bool:
    status = filters.get("status") or "all"
    if status == "open" and item["status"] not in OPEN_STATUSES:
        return False
    if status in ("todo", "ongoing", "waiting", "done", "dropped") and item["status"] != status:
        return False
    if filters.get("due") and not item.get("due"):
        return False
    tag = filters.get("tag") or ""
    if tag and tag not in (item.get("tags") or []):
        return False
    text = (filters.get("text") or "").casefold().strip()
    if text:
        hay = " ".join([item.get("title") or "", item.get("note") or "", " ".join(item.get("tags") or [])])
        return text in hay.casefold()
    return True


class TodoTreeModel(QStandardItemModel):
    move_requested = Signal(dict)      # {"kind": "item"|"group", "id", "group_id", "parent_id", "index"}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._by_parent: Dict[Optional[str], List[Dict[str, Any]]] = {}

    # ----------------------------------------------------------------- build
    def build_outline(self, tree: Dict[str, Any], filters: Dict[str, Any], *, focus_id: str = "",
                      show_empty: bool = False, hide_done: bool = False) -> None:
        self.clear()
        items = tree.get("items") or []
        self._by_parent = {}
        for item in items:
            self._by_parent.setdefault(item.get("parent_id"), []).append(item)
        visible = self._visible_ids(items, filters)
        root = self.invisibleRootItem()
        if focus_id:
            focus = next((i for i in items if i["item_id"] == focus_id), None)
            if focus is not None:
                root.appendRow(self._item_row(focus, visible, hide_done))
            return
        top = self._by_parent.get(None, [])
        self._add_items(root, [i for i in top if not i.get("group_id")], visible, hide_done)
        filtering = any(filters.get(k) for k in ("text", "tag", "due")) or filters.get("status") not in (None, "all")
        for group in tree.get("groups") or []:
            members = [i for i in top if i.get("group_id") == group["group_id"]]
            shown = [i for i in members if i["item_id"] in visible]
            empty = not members if not filtering else not shown
            if empty and not show_empty:
                continue
            header = self._group_row(group)
            self._add_items(header, shown, visible, hide_done)
            root.appendRow(header)

    def build_flat(self, rows: Iterable[Dict[str, Any]], filters: Dict[str, Any]) -> None:
        self.clear()
        self._by_parent = {}
        root = self.invisibleRootItem()
        for row in rows:
            if matches(row, filters):
                cell = self._cell(row)
                cell.setData(True, ROLE_FLAT)
                root.appendRow(cell)

    def _visible_ids(self, items: List[Dict[str, Any]], filters: Dict[str, Any]) -> Set[str]:
        """Matching items plus their ancestors and (so context is kept) their descendants."""
        by_id = {i["item_id"]: i for i in items}
        visible: Set[str] = set()
        for item in items:
            if matches(item, filters):
                visible.add(item["item_id"])
                parent = item.get("parent_id")
                while parent and parent in by_id and parent not in visible:
                    visible.add(parent)
                    parent = by_id[parent].get("parent_id")
        return visible

    def _add_items(self, parent: QStandardItem, rows: List[Dict[str, Any]], visible: Set[str],
                   hide_done: bool) -> None:
        open_rows = [r for r in rows if r["item_id"] in visible and r["status"] not in CLOSED_STATUSES]
        closed = [r for r in rows if r["item_id"] in visible and r["status"] in CLOSED_STATUSES]
        for row in open_rows:
            parent.appendRow(self._item_row(row, visible, hide_done))
        if closed and not hide_done:
            fold = QStandardItem(f"Done ({len(closed)})")
            fold.setData("fold", ROLE_KIND)
            fold.setFlags(Qt.ItemFlag.ItemIsEnabled)
            for row in closed:
                fold.appendRow(self._item_row(row, visible, hide_done))
            parent.appendRow(fold)

    def _item_row(self, row: Dict[str, Any], visible: Set[str], hide_done: bool) -> QStandardItem:
        cell = self._cell(row)
        kids = self._by_parent.get(row["item_id"], [])
        for kid in kids:                       # children stay inline (dimmed when closed)
            if kid["item_id"] in visible and not (hide_done and kid["status"] in CLOSED_STATUSES):
                cell.appendRow(self._item_row(kid, visible, hide_done))
        cell.setData(self._progress(row["item_id"]), ROLE_PROGRESS)
        return cell

    def _progress(self, item_id: str):
        done = total = 0
        stack = list(self._by_parent.get(item_id, []))
        while stack:
            kid = stack.pop()
            if kid["status"] != "dropped":
                total += 1
                done += kid["status"] == "done"
            stack.extend(self._by_parent.get(kid["item_id"], []))
        return (done, total) if total else None

    def ongoing_below(self, item_id: str) -> bool:
        stack = list(self._by_parent.get(item_id, []))
        while stack:
            kid = stack.pop()
            if kid["status"] == "ongoing":
                return True
            stack.extend(self._by_parent.get(kid["item_id"], []))
        return False

    @staticmethod
    def _cell(row: Dict[str, Any]) -> QStandardItem:
        cell = QStandardItem(row.get("title") or "")
        cell.setData("item", ROLE_KIND)
        cell.setData(row["item_id"], ROLE_ID)
        cell.setData(row, ROLE_DATA)
        cell.setToolTip(_tooltip(row))
        cell.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
                      | Qt.ItemFlag.ItemIsDropEnabled)
        return cell

    @staticmethod
    def _group_row(group: Dict[str, Any]) -> QStandardItem:
        cell = QStandardItem(group["title"])
        cell.setData("group", ROLE_KIND)
        cell.setData(group["group_id"], ROLE_ID)
        cell.setData(group, ROLE_DATA)
        cell.setToolTip(f"{group['title']}: {group.get('open_count', 0)} open of {group.get('item_count', 0)}")
        cell.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
                      | Qt.ItemFlag.ItemIsDropEnabled)
        return cell

    # ------------------------------------------------------------- dragging
    def supportedDropActions(self):
        return Qt.DropAction.MoveAction

    def mimeTypes(self):
        return [MIME]

    def mimeData(self, indexes):
        index = next((i for i in indexes if i.isValid()), None)
        data = QMimeData()
        if index is not None:
            data.setData(MIME, json.dumps({"kind": index.data(ROLE_KIND), "id": index.data(ROLE_ID)}).encode())
        return data

    def canDropMimeData(self, data, action, row, column, parent):
        return data.hasFormat(MIME)

    def dropMimeData(self, data, action, row, column, parent):
        if not data.hasFormat(MIME):
            return False
        dragged = json.loads(bytes(data.data(MIME)).decode() or "{}")
        target = self.drop_target(dragged, row, parent)
        if target:
            self.move_requested.emit(target)
        return False

    def drop_target(self, dragged: Dict[str, Any], row: int, parent) -> Optional[Dict[str, Any]]:
        kind, target_kind = dragged.get("kind"), parent.data(ROLE_KIND) if parent.isValid() else None
        if kind == "group":
            groups = [self.item(r) for r in range(self.rowCount()) if self.item(r).data(ROLE_KIND) == "group"]
            index = len(groups) if row < 0 else sum(1 for r in range(min(row, self.rowCount()))
                                                    if self.item(r).data(ROLE_KIND) == "group")
            return {"kind": "group", "id": dragged["id"], "index": index} if target_kind is None else None
        if kind != "item" or target_kind == "fold":
            return None
        index = None if row < 0 else row
        if target_kind == "group":
            return {"kind": "item", "id": dragged["id"], "group_id": parent.data(ROLE_ID), "parent_id": None,
                    "index": index}
        if target_kind == "item":
            if parent.data(ROLE_ID) == dragged["id"]:
                return None
            return {"kind": "item", "id": dragged["id"], "parent_id": parent.data(ROLE_ID), "index": index}
        ungrouped = sum(1 for r in range(self.rowCount()) if self.item(r).data(ROLE_KIND) == "item")
        return {"kind": "item", "id": dragged["id"], "group_id": None, "parent_id": None,
                "index": None if row < 0 else min(row, ungrouped)}


def _tooltip(row: Dict[str, Any]) -> str:
    lines = [row.get("title") or ""]
    if row.get("status") == "waiting" and row.get("status_reason"):
        lines.append(f"Waiting on: {row['status_reason']}")
    if row.get("due"):
        lines.append(f"Due {row['due']}")
    if row.get("note"):
        lines.append(str(row["note"])[:300])
    suggestion = row.get("suggestion") or {}
    if suggestion.get("reason"):
        lines.append(f"✓ Looks done: {suggestion['reason']}")
    origin = row.get("origin") or {}
    if origin.get("label"):
        lines.append(origin["label"])
    return "\n".join(lines)
