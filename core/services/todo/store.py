"""To-do storage plumbing: one guarded write unit with automatic undo, and post-commit events.

Every mutation runs inside ``TodoStore.write(label)``. It holds ``ProjectManager.db_lock``
and a savepoint on the project's one connection, and gives a ``Change`` whose ``save`` and
``remove`` record each row's state before its first change in the unit. That record *is*
the undo step: undo writes the old rows back (parents first) and deletes rows the change
created. Events go out only after the savepoint is released.

Undo history is per open project (bound to the connection), in memory, last
``UNDO_DEPTH`` changes. An older change can be undone only while no later change touched
the same rows.
"""
from __future__ import annotations

import logging
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set

from core.db import todo_queries as q

logger = logging.getLogger(__name__)
UNDO_DEPTH = 100
_ORDER = ("todo_lists", "todo_groups", "todo_items")


@dataclass
class Change:
    label: str
    conn: Any
    before: Dict[str, Dict[str, Optional[Dict[str, Any]]]] = field(
        default_factory=lambda: {table: {} for table in _ORDER})
    lists: Set[str] = field(default_factory=set)
    items: List[str] = field(default_factory=list)
    completed: List[str] = field(default_factory=list)
    suggested: List[str] = field(default_factory=list)
    parent_offers: List[str] = field(default_factory=list)
    token: str = ""

    def _remember(self, table: str, pk_value: str) -> None:
        if pk_value in self.before[table]:
            return
        pk = q.TABLES[table][0]
        rows = q.select(self.conn, table, f"{pk}=?", (pk_value,))
        self.before[table][pk_value] = rows[0] if rows else None   # None = created by this change

    def save(self, table: str, row: Dict[str, Any]) -> Dict[str, Any]:
        pk = q.TABLES[table][0]
        self._remember(table, row[pk])
        if table == "todo_items":
            previous = self.before[table].get(row[pk])
            row["revision"] = int(row.get("revision") or (previous or {}).get("revision") or 0) + 1
            row["updated_at"] = q.now()
            self._touch_item(row)
        elif table == "todo_lists":
            row["updated_at"] = q.now()
            self.lists.add(row["list_id"])
        else:
            self.lists.add(row["list_id"])
        q.upsert(self.conn, table, row)
        return row

    def remove(self, table: str, ids: Sequence[str]) -> None:
        if table == "todo_items":
            ids = q.subtree_ids(self.conn, ids)
        for row in q.by_ids(self.conn, table, ids):
            pk = q.TABLES[table][0]
            self._remember(table, row[pk])
            self.lists.add(row["list_id"])
            if table == "todo_items":
                self._touch_item(row)
        q.delete(self.conn, table, ids)

    def _touch_item(self, row: Dict[str, Any]) -> None:
        self.lists.add(row["list_id"])
        if row["item_id"] not in self.items:
            self.items.append(row["item_id"])

    def touched(self) -> Set[str]:
        return {pk for table in _ORDER for pk in self.before[table]}


@dataclass
class _UndoEntry:
    token: str
    label: str
    before: Dict[str, Dict[str, Optional[Dict[str, Any]]]]
    touched: Set[str]


class TodoStore:
    def __init__(self, project_manager: Any, bus: Any = None) -> None:
        self.project_manager, self.bus = project_manager, bus
        self._history: deque = deque(maxlen=UNDO_DEPTH)
        self._history_conn: Any = None

    @property
    def conn(self) -> Any:
        db = getattr(self.project_manager, "db_intelligence", None)
        conn = getattr(db, "_conn", None)
        if conn is None:
            raise ValueError("Open a project first.")
        return conn

    def read(self, table: str, where: str = "1=1", params: Sequence[Any] = (),
             order: str = "position, rowid") -> List[Dict[str, Any]]:
        with self.project_manager.db_lock:
            return q.select(self.conn, table, where, params, order)

    @contextmanager
    def write(self, label: str, *, journal: bool = True) -> Iterator[Change]:
        with self.project_manager.db_lock:
            conn = self.conn
            name = "todo_" + uuid.uuid4().hex
            conn.execute(f"SAVEPOINT {name}")
            change = Change(label, conn)
            try:
                yield change
                conn.execute(f"RELEASE SAVEPOINT {name}")
            except Exception:
                conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
                conn.execute(f"RELEASE SAVEPOINT {name}")
                raise
            if journal and change.touched():
                change.token = self._journal(conn, change)
        self._emit(change)

    # ------------------------------------------------------------------- undo
    def _journal(self, conn: Any, change: Change) -> str:
        if conn is not self._history_conn:
            self._history.clear()
            self._history_conn = conn
        token = uuid.uuid4().hex
        self._history.append(_UndoEntry(token, change.label, change.before, change.touched()))
        return token

    def last_undo(self) -> Optional[Dict[str, str]]:
        if self._history and self._history_conn is self.conn:
            entry = self._history[-1]
            return {"token": entry.token, "label": entry.label}
        return None

    def undo(self, token: str = "") -> Change:
        entry = self._take(token)
        with self.write(f"Undo {entry.label}", journal=False) as change:
            for table in _ORDER:
                rows = [row for row in entry.before[table].values() if row is not None]
                for row in (_parents_first(rows) if table == "todo_items" else rows):
                    change.save(table, dict(row))
            for table in reversed(_ORDER):
                created = [pk for pk, row in entry.before[table].items() if row is None]
                if created:
                    change.remove(table, created)
        return change

    def _take(self, token: str) -> _UndoEntry:
        if self._history_conn is not self.conn or not self._history:
            raise ValueError("Nothing to undo.")
        entries = list(self._history)
        index = next((i for i, e in enumerate(entries) if e.token == token), None) if token else len(entries) - 1
        if index is None:
            raise ValueError("That change can no longer be undone.")
        entry = entries[index]
        if any(entry.touched & later.touched for later in entries[index + 1:]):
            raise ValueError("Something changed those items since; undo the later change first.")
        del self._history[index]
        return entry

    # ----------------------------------------------------------------- events
    def _emit(self, change: Change) -> None:
        signal = getattr(self.bus, "todo_changed", None)
        if signal is None or not (change.lists or change.items):
            return
        from core.events.domains.todo_events import TodoEvent, TodoPayload
        try:
            signal.emit(TodoEvent.CHANGED, TodoPayload(
                tuple(sorted(change.lists)), tuple(change.items), change.label, change.token,
                tuple(change.parent_offers)))
            if change.completed:
                signal.emit(TodoEvent.COMPLETED, TodoPayload(
                    tuple(sorted(change.lists)), tuple(change.completed), change.label, change.token))
            if change.suggested:
                signal.emit(TodoEvent.SUGGESTED, TodoPayload(
                    tuple(sorted(change.lists)), tuple(change.suggested), change.label, change.token))
        except RuntimeError:          # bus deleted at shutdown
            logger.debug("To-do event not delivered", exc_info=True)


def _parents_first(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ids = {row["item_id"] for row in rows}
    placed: Set[str] = set()
    ordered: List[Dict[str, Any]] = []
    pending = list(rows)
    while pending:
        ready = [r for r in pending if r.get("parent_id") not in ids or r.get("parent_id") in placed]
        if not ready:                 # a cycle cannot exist in stored data; keep going safely
            ready = pending[:1]
        for row in ready:
            ordered.append(row)
            placed.add(row["item_id"])
        pending = [r for r in pending if r["item_id"] not in placed]
    return ordered
