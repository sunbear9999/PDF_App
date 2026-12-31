"""Reading and changing a project file that is not open in Papyrus."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Optional

from core.db import source_paths
from core.db.graph_db import GraphDB
from core.services.example_project.bundle import MARK_KEY


@contextmanager
def closed_project(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    """A short connection of its own. Never use it on the project Papyrus has open."""
    conn = sqlite3.connect(str(path)) if write else sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        yield conn
        if write:
            conn.commit()
    finally:
        conn.close()


def metadata(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
    return str(row[0] or "") if row else ""


def set_metadata(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", (key, value))


def read_mark(text: str) -> Optional[dict[str, Any]]:
    """The mark of a copy of the example, or None for any other project."""
    try:
        mark = json.loads(text or "null")
    except ValueError:
        return None
    return mark if isinstance(mark, dict) and mark.get("id") else None


def mark_of(path: Path) -> Optional[dict[str, Any]]:
    try:
        with closed_project(path) as conn:
            return read_mark(metadata(conn, MARK_KEY))
    except sqlite3.Error:
        return None


def source_places(conn: sqlite3.Connection) -> dict[str, str]:
    """{document id: its path}"""
    return dict(conn.execute("SELECT id, path FROM sources").fetchall())


def move_sources(conn: sqlite3.Connection, new_path: Callable[[str], Optional[str]]) -> int:
    """Point documents at other files. ``new_path(old)`` returns None for one that stays."""
    graph, moved = GraphDB(SimpleNamespace(_conn=conn)), 0
    for (old,) in conn.execute("SELECT path FROM sources WHERE path IS NOT NULL").fetchall():
        new = new_path(old)
        if not new or new == old:
            continue
        source_paths.rewrite(conn, old, new)
        graph.rename_source_entity(old, new, commit=False)
        moved += 1
    return moved
