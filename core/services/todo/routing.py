"""Adding to the To-do list: routing, duplicate handling and container diffs.

* **Routing.** A request names a kind; the kind names its default group. The active
  list's ``settings.routes`` may redirect a group key elsewhere
  (``{"entities_to_investigate": {"list_id": "…", "group_key": "…"}}``). An explicit
  ``list_id`` / ``group_key`` on the request wins over both.
* **Duplicates.** A linked thing (same kind and duplicate key) is added once per
  project. Adding it again appends a new note to the existing item, if there is one.
* **Containers** (a whole Reading List): adding it again diffs the request's children
  against the existing item's children and reports how many are new; with
  ``append_new_children`` it adds only those.

All functions run inside ``TodoStore.write`` and use the ``Change`` they are given.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

from core.db import todo_queries as q
from core.models import todo_models as m
from core.registries.todo_registry import TodoKindSpec, TodoRegistry
from core.services.todo.store import Change


def new_id() -> str:
    return uuid.uuid4().hex


def clean_title(text: Any) -> str:
    title = " ".join(str(text or "").split())[:m.MAX_TITLE_CHARS]
    if not title:
        raise ValueError("A to-do needs a title.")
    return title


def clean_tags(tags: Any) -> List[str]:
    out: List[str] = []
    for tag in tags or []:
        tag = " ".join(str(tag or "").split())[:60]
        if tag and tag not in out:
            out.append(tag)
    return out[:m.MAX_TAGS]


def kind_spec(registry: TodoRegistry, kind: str) -> TodoKindSpec:
    return registry.kind(kind) or registry.kind("task")


def dedupe_key(spec: TodoKindSpec, link: Dict[str, Any]) -> str:
    try:
        return str(spec.dedupe(dict(link or {})) or "").strip() if link else ""
    except Exception:            # a plugin kind's key function failed: never dedupe
        return ""


# ------------------------------------------------------------------- groups
def ensure_group(change: Change, registry: TodoRegistry, list_id: str, group_key: str) -> Optional[Dict[str, Any]]:
    """The list's row for ``group_key`` (created on first use); None for the ungrouped top."""
    if not group_key:
        return None
    rows = q.select(change.conn, "todo_groups", "list_id=? AND group_key=?", (list_id, group_key))
    if rows:
        return rows[0]
    spec = registry.group(group_key)
    label = spec.label if spec else group_key.replace("_", " ").capitalize()
    return change.save("todo_groups", {
        "group_id": new_id(), "list_id": list_id, "group_key": group_key, "title": label,
        "icon": spec.icon if spec else "", "position": spec.order if spec else _next_group_position(change, list_id),
        "collapsed": int(bool(spec and spec.collapsed)), "created_at": q.now()})


def _next_group_position(change: Change, list_id: str) -> int:
    row = change.conn.execute("SELECT MAX(position) FROM todo_groups WHERE list_id=?", (list_id,)).fetchone()
    return int(row[0] if row and row[0] is not None else 0) + 1


def live_list(change: Change, list_id: str) -> Optional[Dict[str, Any]]:
    rows = q.select(change.conn, "todo_lists", "list_id=? AND archived=0", (list_id,)) if list_id else []
    return rows[0] if rows else None


def route(change: Change, request: m.TodoAddRequest, spec: TodoKindSpec,
          active_list_id: str) -> Tuple[str, str]:
    """(list_id, group_key) for a new top-level item."""
    explicit_list = live_list(change, request.list_id)
    if explicit_list or request.group_key is not None:
        target = explicit_list or live_list(change, active_list_id)
        if target is None:
            raise ValueError("That to-do list no longer exists.")
        return target["list_id"], request.group_key if request.group_key is not None else spec.group
    active = live_list(change, active_list_id)
    if active is None:
        raise ValueError("Choose a to-do list first.")
    redirect = (active.get("settings") or {}).get("routes", {}).get(spec.group) or {}
    target = live_list(change, str(redirect.get("list_id") or "")) or active
    return target["list_id"], str(redirect.get("group_key") or spec.group)


# ---------------------------------------------------------------------- add
def new_item_row(request: m.TodoAddRequest, spec: TodoKindSpec, list_id: str,
                 group_id: Optional[str], parent_id: Optional[str], position: int) -> Dict[str, Any]:
    if request.status not in m.STATUSES:
        raise ValueError(f"Unknown status {request.status!r}.")
    link = dict(request.link or {})
    created = q.now()
    return {
        "item_id": new_id(), "list_id": list_id, "group_id": group_id, "parent_id": parent_id,
        "position": position, "title": clean_title(request.title),
        "note": str(request.note or "")[:m.MAX_NOTE_CHARS], "status": request.status, "status_reason": "",
        "priority": max(0, min(2, int(request.priority or 0))), "due": request.due or None,
        "tags": clean_tags(request.tags), "kind": spec.kind, "link": link,
        "dedupe_key": dedupe_key(spec, link) or None, "source_id": _source_of(spec, link),
        "widget": dict(request.widget or {}), "command": str(request.command or ""),
        "origin": dict(request.origin or {}), "suggestion": {}, "created_at": created, "updated_at": created,
        "completed_at": created if request.status == "done" else None, "revision": 0}


def _source_of(spec: TodoKindSpec, link: Dict[str, Any]) -> Optional[str]:
    try:
        return spec.source_of(link) if link else None
    except Exception:
        return None


def insert_tree(change: Change, registry: TodoRegistry, request: m.TodoAddRequest, list_id: str,
                group_id: Optional[str], parent_id: Optional[str]) -> List[str]:
    """Insert the request, its children and its quick-add steps; returns new ids, root first."""
    spec = kind_spec(registry, request.kind)
    position = q.next_position(change.conn, list_id, group_id, parent_id)
    row = change.save("todo_items", new_item_row(request, spec, list_id, group_id, parent_id, position))
    ids = [row["item_id"]]
    for child in request.children[:m.MAX_CHILDREN]:
        ids.extend(insert_tree(change, registry, child, list_id, group_id, row["item_id"]))
    for step in [s for s in request.steps if str(s).strip()][:m.MAX_CHILDREN]:
        ids.extend(insert_tree(change, registry, m.TodoAddRequest(title=step), list_id, group_id, row["item_id"]))
    return ids


def add(change: Change, registry: TodoRegistry, request: m.TodoAddRequest, active_list_id: str) -> m.TodoAddResult:
    spec = kind_spec(registry, request.kind)
    key = dedupe_key(spec, request.link)
    existing = q.find_duplicate(change.conn, spec.kind, key) if key else None
    if existing is not None:
        return _readd(change, registry, spec, existing, request)
    parent = _parent(change, request.parent_id)
    exact_group = _group_row(change, request.group_id) if request.group_id and parent is None else None
    if parent is not None:
        list_id, group_id = parent["list_id"], parent["group_id"]
    elif exact_group is not None:
        list_id, group_id = exact_group["list_id"], exact_group["group_id"]
    else:
        list_id, group_key = route(change, request, spec, active_list_id)
        group = ensure_group(change, registry, list_id, group_key)
        group_id = group["group_id"] if group else None
    ids = insert_tree(change, registry, request, list_id, group_id, parent["item_id"] if parent else None)
    return _result(change, m.ADDED, ids[0], list_id, group_id, tuple(ids))


def _group_row(change: Change, group_id: str) -> Optional[Dict[str, Any]]:
    rows = q.by_ids(change.conn, "todo_groups", [group_id])
    if not rows:
        raise ValueError("That group no longer exists.")
    return rows[0]


def _parent(change: Change, parent_id: str) -> Optional[Dict[str, Any]]:
    if not parent_id:
        return None
    rows = q.by_ids(change.conn, "todo_items", [parent_id])
    if not rows:
        raise ValueError("The item to add under no longer exists.")
    return rows[0]


def _readd(change: Change, registry: TodoRegistry, spec: TodoKindSpec, existing: Dict[str, Any],
           request: m.TodoAddRequest) -> m.TodoAddResult:
    status = m.DUPLICATE
    added: Tuple[str, ...] = ()
    new_children: List[m.TodoAddRequest] = []
    if spec.container and request.children:
        present = {row.get("dedupe_key") for row in q.select(
            change.conn, "todo_items", "parent_id=?", (existing["item_id"],))}
        new_children = [c for c in request.children
                        if (dedupe_key(kind_spec(registry, c.kind), c.link) or None) not in present]
        if new_children and request.append_new_children:
            ids: List[str] = []
            for child in new_children:
                ids.extend(insert_tree(change, registry, child, existing["list_id"], existing["group_id"],
                                       existing["item_id"]))
            added, status, new_children = tuple(ids), m.CHILDREN_ADDED, []
        elif new_children:
            status = m.HAS_NEW
    note = str(request.note or "").strip()
    if note and note not in (existing.get("note") or ""):
        row = dict(existing)
        row["note"] = ((row.get("note") or "").rstrip() + "\n\n" + note).strip()[:m.MAX_NOTE_CHARS]
        change.save("todo_items", row)
        status = m.NOTE_APPENDED if status == m.DUPLICATE else status
    return _result(change, status, existing["item_id"], existing["list_id"], existing["group_id"], added,
                   new_children=len(new_children), item_status=existing["status"])


def _result(change: Change, status: str, item_id: str, list_id: str, group_id: Optional[str],
            added: Tuple[str, ...], new_children: int = 0, item_status: str = "todo") -> m.TodoAddResult:
    group = q.by_ids(change.conn, "todo_groups", [group_id]) if group_id else []
    lst = q.by_ids(change.conn, "todo_lists", [list_id])
    return m.TodoAddResult(status, item_id, list_id, group_id, group[0]["title"] if group else "",
                           lst[0]["title"] if lst else "", added, new_children, item_status=item_status)
