"""Item mutations: edit, status (with the parent offer), move/indent, split, delete, suggestions.

Each function takes the ``Change`` of a ``TodoStore.write`` unit, so every edit here is
undoable and announced after commit. Siblings are the items sharing a list, a parent,
and (at the top level) a group; a child always carries its parent's list and group.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from core.db import todo_queries as q
from core.models import todo_models as m
from core.services.todo.routing import clean_tags, clean_title, new_id
from core.services.todo.store import Change

EDITABLE = ("title", "note", "priority", "due", "tags", "status_reason", "link", "widget", "command")


def get(change: Change, item_id: str) -> Dict[str, Any]:
    rows = q.by_ids(change.conn, "todo_items", [item_id])
    if not rows:
        raise ValueError("That to-do no longer exists.")
    return rows[0]


def siblings(change: Change, row: Dict[str, Any], exclude: str = "") -> List[Dict[str, Any]]:
    if row.get("parent_id"):
        rows = q.select(change.conn, "todo_items", "parent_id=?", (row["parent_id"],))
    else:
        rows = q.select(change.conn, "todo_items", "list_id=? AND parent_id IS NULL AND group_id IS ?",
                        (row["list_id"], row.get("group_id")))
    return [r for r in rows if r["item_id"] != exclude]


def children(change: Change, item_id: str) -> List[Dict[str, Any]]:
    return q.select(change.conn, "todo_items", "parent_id=?", (item_id,))


# --------------------------------------------------------------------- edit
def update(change: Change, item_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    row = get(change, item_id)
    unknown = set(fields) - set(EDITABLE)
    if unknown:
        raise ValueError(f"These fields cannot be edited: {', '.join(sorted(unknown))}.")
    for name, value in fields.items():
        if name == "title":
            value = clean_title(value)
        elif name == "note":
            value = str(value or "")[:m.MAX_NOTE_CHARS]
        elif name == "priority":
            value = max(0, min(2, int(value or 0)))
        elif name == "tags":
            value = clean_tags(value)
        elif name == "due":
            value = str(value) if value else None
        elif name in ("link", "widget"):
            value = dict(value or {})
        row[name] = value
    return change.save("todo_items", row)


# ------------------------------------------------------------------- status
def set_status(change: Change, item_ids: Sequence[str], status: str, *, reason: str = "",
               cascade: bool = False, auto_parent: bool = False) -> None:
    if status not in m.STATUSES:
        raise ValueError(f"Unknown status {status!r}.")
    ids = q.subtree_ids(change.conn, item_ids) if cascade else list(dict.fromkeys(item_ids))
    parents: List[str] = []
    for row in q.by_ids(change.conn, "todo_items", ids):
        _apply_status(change, row, status, reason if row["item_id"] in item_ids else "")
        if row.get("parent_id") and row["parent_id"] not in ids and row["parent_id"] not in parents:
            parents.append(row["parent_id"])
    if status in m.CLOSED_STATUSES:
        _offer_parents(change, parents, auto_parent)


def _apply_status(change: Change, row: Dict[str, Any], status: str, reason: str) -> None:
    previous = row["status"]
    if previous == status and (status != "waiting" or row.get("status_reason") == reason):
        return
    row["status"] = status
    row["status_reason"] = reason if status == "waiting" else ""
    row["completed_at"] = q.now() if status == "done" else None
    if status in m.CLOSED_STATUSES:
        row["suggestion"] = {}
    change.save("todo_items", row)
    if status == "done" and previous != "done":
        change.completed.append(row["item_id"])


def _offer_parents(change: Change, parent_ids: Iterable[str], auto: bool) -> None:
    """Parents whose children are now all closed (at least one done): offer, or complete when ``auto``."""
    for parent_id in parent_ids:
        parent = q.by_ids(change.conn, "todo_items", [parent_id])
        if not parent or parent[0]["status"] in m.CLOSED_STATUSES:
            continue
        kids = children(change, parent_id)
        if not kids or any(k["status"] in m.OPEN_STATUSES for k in kids) or not any(
                k["status"] == "done" for k in kids):
            continue
        if auto:
            _apply_status(change, parent[0], "done", "")
            if parent[0].get("parent_id"):
                _offer_parents(change, [parent[0]["parent_id"]], auto)
        elif parent_id not in change.parent_offers:
            change.parent_offers.append(parent_id)


def suggest_done(change: Change, item_ids: Sequence[str], reason: str, evidence: Optional[Dict] = None) -> None:
    for row in q.by_ids(change.conn, "todo_items", item_ids):
        current = row.get("suggestion") or {}
        if row["status"] in m.CLOSED_STATUSES or current.get("reason") == reason \
                or reason in (current.get("dismissed") or []):
            continue                     # a dismissed "looks done" is never offered again for the same reason
        row["suggestion"] = {"reason": reason, "evidence": dict(evidence or {}), "at": q.now(),
                             "dismissed": list(current.get("dismissed") or [])}
        change.save("todo_items", row)
        change.suggested.append(row["item_id"])


def clear_suggestion(change: Change, item_ids: Sequence[str]) -> None:
    """Dismiss: the reason is remembered so detectors do not suggest it again."""
    for row in q.by_ids(change.conn, "todo_items", item_ids):
        current = row.get("suggestion") or {}
        if current.get("reason"):
            dismissed = list(current.get("dismissed") or []) + [current["reason"]]
            row["suggestion"] = {"dismissed": dismissed[-20:]}
            change.save("todo_items", row)


# --------------------------------------------------------------------- move
def place(change: Change, item_id: str, *, list_id: Optional[str] = None, group_id: Any = ...,
          parent_id: Any = ..., index: Optional[int] = None) -> Dict[str, Any]:
    """Move an item (and its subtree) to a list/group/parent at ``index`` (None = last)."""
    row = get(change, item_id)
    parent = None
    if parent_id is not ... and parent_id:
        parent = get(change, parent_id)
        if parent_id in q.subtree_ids(change.conn, [item_id]):
            raise ValueError("An item cannot go under itself.")
    old_key = (row["list_id"], row.get("parent_id"), row.get("group_id"))
    old_siblings = siblings(change, row, exclude=item_id)
    if parent is not None:
        row.update(parent_id=parent["item_id"], list_id=parent["list_id"], group_id=parent["group_id"])
    else:
        if parent_id is not ...:
            row["parent_id"] = None
        if list_id:
            row["list_id"] = list_id
        if group_id is not ...:
            row["group_id"] = group_id or None
    _check_group(change, row)
    peers = siblings(change, row, exclude=item_id)
    index = len(peers) if index is None else max(0, min(int(index), len(peers)))
    peers.insert(index, row)
    _renumber(change, peers)
    if old_key != (row["list_id"], row.get("parent_id"), row.get("group_id")):
        _renumber(change, old_siblings)
    _carry_subtree(change, row)
    return row


def _check_group(change: Change, row: Dict[str, Any]) -> None:
    if row.get("group_id"):
        group = q.by_ids(change.conn, "todo_groups", [row["group_id"]])
        if not group or group[0]["list_id"] != row["list_id"]:
            raise ValueError("That group is not in this list.")


def _renumber(change: Change, rows: List[Dict[str, Any]]) -> None:
    for position, row in enumerate(rows):
        if row.get("position") != position:
            row["position"] = position
            change.save("todo_items", row)


def _carry_subtree(change: Change, root: Dict[str, Any]) -> None:
    change.save("todo_items", root)
    for row in q.by_ids(change.conn, "todo_items", q.subtree_ids(change.conn, [root["item_id"]])[1:]):
        if row["list_id"] != root["list_id"] or row.get("group_id") != root.get("group_id"):
            row.update(list_id=root["list_id"], group_id=root.get("group_id"))
            change.save("todo_items", row)


def indent(change: Change, item_id: str) -> Dict[str, Any]:
    row = get(change, item_id)
    peers = siblings(change, row)
    index = next(i for i, peer in enumerate(peers) if peer["item_id"] == item_id)
    if index == 0:
        raise ValueError("There is no item above to indent under.")
    return place(change, item_id, parent_id=peers[index - 1]["item_id"])


def outdent(change: Change, item_id: str) -> Dict[str, Any]:
    row = get(change, item_id)
    if not row.get("parent_id"):
        raise ValueError("This item is already at the top level.")
    parent = get(change, row["parent_id"])
    peers = siblings(change, parent)
    index = next(i for i, peer in enumerate(peers) if peer["item_id"] == parent["item_id"]) + 1
    if parent.get("parent_id"):
        return place(change, item_id, parent_id=parent["parent_id"], index=index)
    return place(change, item_id, parent_id=None, group_id=parent.get("group_id"), index=index)


def shift(change: Change, item_id: str, step: int) -> Dict[str, Any]:
    row = get(change, item_id)
    peers = siblings(change, row)
    index = next(i for i, peer in enumerate(peers) if peer["item_id"] == item_id)
    target = max(0, min(len(peers) - 1, index + step))
    if target == index:
        return row
    peers.insert(target, peers.pop(index))
    _renumber(change, peers)
    return row


# ---------------------------------------------------------- split / delete
def split(change: Change, item_id: str, lines: Sequence[str]) -> List[str]:
    parent = get(change, item_id)
    start = len(children(change, item_id))
    ids = []
    for offset, line in enumerate(l for l in lines if str(l or "").strip()):
        created = q.now()
        row = {"item_id": new_id(), "list_id": parent["list_id"], "group_id": parent["group_id"],
               "parent_id": item_id, "position": start + offset, "title": clean_title(line.lstrip("-*☐ \t")),
               "note": "", "status": "todo", "status_reason": "", "priority": 0, "due": None, "tags": [],
               "kind": "task", "link": {}, "dedupe_key": None, "source_id": None, "widget": {}, "command": "",
               "origin": {"action": "split", "from": item_id}, "suggestion": {}, "created_at": created,
               "updated_at": created, "completed_at": None, "revision": 0}
        ids.append(change.save("todo_items", row)["item_id"])
    if not ids:
        raise ValueError("Write at least one step.")
    return ids


def remove(change: Change, item_ids: Sequence[str]) -> None:
    rows = q.by_ids(change.conn, "todo_items", item_ids)
    change.remove("todo_items", [r["item_id"] for r in rows])
    for row in rows:                             # close the gap the items left
        if q.by_ids(change.conn, "todo_items", [row.get("parent_id")]) or not row.get("parent_id"):
            _renumber(change, siblings(change, row, exclude=row["item_id"]))
