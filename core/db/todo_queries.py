"""To-do lists, groups and items: project tables (intelligence migration 7) and row helpers.

The tables live in the project database beside the intelligence tables and are created
by ``IntelligenceDB.init_tables`` (additive, idempotent). Every function here runs on
the caller's connection; ``TodoStore`` holds ``ProjectManager.db_lock`` and the
savepoint around them, and callers stay off the Qt thread.

Rows are plain dicts whose JSON columns are decoded (``settings``, ``tags``, ``link``,
``widget``, ``origin``, ``suggestion``), so an undo snapshot is just the dicts read
before a change.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

MIGRATION_VERSION = 7  # 2-6 are taken by intelligence_db, the decision journal and the FTS index
STATUSES = ("todo", "ongoing", "waiting", "done", "dropped")
_STATUS_SQL = ",".join(f"'{s}'" for s in STATUSES)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS todo_lists (
    list_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    settings_json TEXT NOT NULL DEFAULT '{{}}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS todo_groups (
    group_id TEXT PRIMARY KEY,
    list_id TEXT NOT NULL REFERENCES todo_lists(list_id) ON DELETE CASCADE,
    group_key TEXT,
    title TEXT NOT NULL,
    icon TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    collapsed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_todo_groups_key ON todo_groups(list_id, group_key)
    WHERE group_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS todo_items (
    item_id TEXT PRIMARY KEY,
    list_id TEXT NOT NULL REFERENCES todo_lists(list_id) ON DELETE CASCADE,
    group_id TEXT REFERENCES todo_groups(group_id) ON DELETE SET NULL,
    parent_id TEXT REFERENCES todo_items(item_id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ({_STATUS_SQL})),
    status_reason TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0,
    due TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    kind TEXT NOT NULL DEFAULT 'task',
    link_json TEXT NOT NULL DEFAULT '{{}}',
    dedupe_key TEXT,
    source_id TEXT,
    widget_json TEXT NOT NULL DEFAULT '{{}}',
    command TEXT NOT NULL DEFAULT '',
    origin_json TEXT NOT NULL DEFAULT '{{}}',
    suggestion_json TEXT NOT NULL DEFAULT '{{}}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_todo_items_tree ON todo_items(list_id, group_id, parent_id, position);
CREATE INDEX IF NOT EXISTS idx_todo_items_dedupe ON todo_items(kind, dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_todo_items_status ON todo_items(list_id, status, due);
CREATE INDEX IF NOT EXISTS idx_todo_items_source ON todo_items(source_id) WHERE source_id IS NOT NULL
"""

LIST_COLS = ("list_id", "title", "position", "archived", "settings_json", "created_at", "updated_at")
GROUP_COLS = ("group_id", "list_id", "group_key", "title", "icon", "position", "collapsed", "created_at")
ITEM_COLS = ("item_id", "list_id", "group_id", "parent_id", "position", "title", "note", "status",
             "status_reason", "priority", "due", "tags_json", "kind", "link_json", "dedupe_key", "source_id",
             "widget_json", "command", "origin_json", "suggestion_json", "created_at", "updated_at",
             "completed_at", "revision")
TABLES = {"todo_lists": ("list_id", LIST_COLS), "todo_groups": ("group_id", GROUP_COLS),
          "todo_items": ("item_id", ITEM_COLS)}
_JSON = {"settings_json": ("settings", dict), "tags_json": ("tags", list), "link_json": ("link", dict),
         "widget_json": ("widget", dict), "origin_json": ("origin", dict),
         "suggestion_json": ("suggestion", dict)}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_tables(conn: Any) -> None:
    conn.execute("INSERT OR IGNORE INTO intelligence_schema_migrations (version, description, applied_at) "
                 "VALUES (?, ?, ?)", (MIGRATION_VERSION, "project to-do lists, groups and items", now()))
    for statement in _SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)


# ------------------------------------------------------------------ row codec
def decode(cols: Sequence[str], record: Sequence[Any]) -> Dict[str, Any]:
    row: Dict[str, Any] = {}
    for col, value in zip(cols, record):
        if col in _JSON:
            name, kind = _JSON[col]
            try:
                parsed = json.loads(value or "")
            except (TypeError, ValueError):
                parsed = kind()
            row[name] = parsed if isinstance(parsed, kind) else kind()
        else:
            row[col] = value
    return row


def encode(cols: Sequence[str], row: Dict[str, Any]) -> List[Any]:
    values = []
    for col in cols:
        if col in _JSON:
            name, kind = _JSON[col]
            values.append(json.dumps(row.get(name) or kind(), ensure_ascii=False, sort_keys=True))
        else:
            values.append(row.get(col))
    return values


# ---------------------------------------------------------------------- reads
def select(conn: Any, table: str, where: str = "1=1", params: Iterable[Any] = (),
           order: str = "position, rowid") -> List[Dict[str, Any]]:
    """Rows of ``table`` matching a fixed, parameter-bound ``where`` written by this package."""
    _pk, cols = TABLES[table]
    sql = f"SELECT {', '.join(cols)} FROM {table} WHERE {where} ORDER BY {order}"
    return [decode(cols, record) for record in conn.execute(sql, tuple(params)).fetchall()]


def by_ids(conn: Any, table: str, ids: Sequence[str]) -> List[Dict[str, Any]]:
    pk, _cols = TABLES[table]
    rows: List[Dict[str, Any]] = []
    ids = list(dict.fromkeys(i for i in ids if i))
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        marks = ",".join("?" for _ in chunk)
        rows.extend(select(conn, table, f"{pk} IN ({marks})", chunk))
    order = {value: index for index, value in enumerate(ids)}
    return sorted(rows, key=lambda row: order.get(row[pk], 0))


def subtree_ids(conn: Any, item_ids: Sequence[str]) -> List[str]:
    """The items and all their descendants, parents before children."""
    seen: List[str] = []
    frontier = list(dict.fromkeys(item_ids))
    while frontier:
        seen.extend(i for i in frontier if i not in seen)
        marks = ",".join("?" for _ in frontier)
        frontier = [r[0] for r in conn.execute(
            f"SELECT item_id FROM todo_items WHERE parent_id IN ({marks}) ORDER BY position", frontier)]
        frontier = [i for i in frontier if i not in seen]
    return seen


# --------------------------------------------------------------------- writes
def upsert(conn: Any, table: str, row: Dict[str, Any]) -> None:
    """Insert or update in place (never REPLACE: that would delete and cascade to children)."""
    pk, cols = TABLES[table]
    marks = ", ".join("?" for _ in cols)
    updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != pk)
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks}) "
                 f"ON CONFLICT({pk}) DO UPDATE SET {updates}", encode(cols, row))


def delete(conn: Any, table: str, ids: Sequence[str]) -> None:
    pk, _cols = TABLES[table]
    ids = [i for i in ids if i]
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        conn.execute(f"DELETE FROM {table} WHERE {pk} IN ({','.join('?' for _ in chunk)})", chunk)


def find_duplicate(conn: Any, kind: str, dedupe_key: str) -> Optional[Dict[str, Any]]:
    """The existing item for this linked thing, in any list that is not archived."""
    rows = select(conn, "todo_items",
                  "kind=? AND dedupe_key=? AND list_id IN (SELECT list_id FROM todo_lists WHERE archived=0)",
                  (kind, dedupe_key), order="created_at, rowid")
    return rows[0] if rows else None


def find_linked_open(conn: Any, kind: str, dedupe_key: str) -> List[Dict[str, Any]]:
    """Every open item for this linked thing (a work can sit under Sources to find and inside a list)."""
    return select(conn, "todo_items",
                  "kind=? AND dedupe_key=? AND status IN ('todo','ongoing','waiting') "
                  "AND list_id IN (SELECT list_id FROM todo_lists WHERE archived=0)",
                  (kind, dedupe_key), order="created_at, rowid")


def next_position(conn: Any, list_id: str, group_id: Optional[str], parent_id: Optional[str]) -> int:
    row = conn.execute(
        "SELECT MAX(position) FROM todo_items WHERE list_id=? AND group_id IS ? AND parent_id IS ?",
        (list_id, group_id, parent_id)).fetchone()
    return int((row[0] if row and row[0] is not None else -1)) + 1
