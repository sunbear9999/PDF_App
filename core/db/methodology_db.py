"""Storage for the app-wide Methodology Library (one SQLite file, separate from every project).

Lives at ``~/.papyrus_data/methodology/library.db``. It has its own connection and lock, so
it never touches the project database or its ``db_lock``. Document versions are immutable:
replacing a document adds a version, and passages, blocks and vectors belong to a version, so
an old citation still finds the exact text it was made from.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional, Sequence

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE sources (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}',
    origin TEXT NOT NULL DEFAULT 'user', current_version TEXT, removed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, modified_at TEXT NOT NULL);
CREATE TABLE versions (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), number INTEGER NOT NULL,
    checksum TEXT NOT NULL, file_name TEXT NOT NULL DEFAULT '', source_type TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
    index_version TEXT NOT NULL DEFAULT '', blocks_hash TEXT NOT NULL DEFAULT '',
    passage_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE INDEX versions_source ON versions(source_id);
CREATE INDEX versions_checksum ON versions(checksum);
CREATE TABLE blocks (
    version_id TEXT NOT NULL, idx INTEGER NOT NULL, block TEXT NOT NULL, PRIMARY KEY(version_id, idx)) WITHOUT ROWID;
CREATE TABLE passages (
    rowid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, version_id TEXT NOT NULL, idx INTEGER NOT NULL,
    text TEXT NOT NULL, section TEXT NOT NULL DEFAULT '[]', location TEXT NOT NULL DEFAULT '{}',
    spans TEXT NOT NULL DEFAULT '[]', role TEXT NOT NULL DEFAULT 'body');
CREATE INDEX passages_version ON passages(version_id, idx);
CREATE VIRTUAL TABLE passage_fts USING fts5(search_text, tokenize='porter unicode61 remove_diacritics 2');
CREATE TABLE vectors (
    passage INTEGER NOT NULL, version_id TEXT NOT NULL, identity TEXT NOT NULL, vector BLOB NOT NULL,
    PRIMARY KEY(passage, identity)) WITHOUT ROWID;
CREATE INDEX vectors_version ON vectors(version_id, identity);
CREATE TABLE profiles (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    discipline TEXT NOT NULL DEFAULT '', guidance TEXT NOT NULL DEFAULT '', protected INTEGER NOT NULL DEFAULT 0,
    schema_version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, modified_at TEXT NOT NULL);
CREATE TABLE profile_sources (
    profile_id TEXT NOT NULL, source_id TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(profile_id, source_id)) WITHOUT ROWID;
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class LibraryTooNewError(RuntimeError):
    """The library file was written by a newer Papyrus; it is left untouched."""


class MethodologyDB:
    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.RLock()
        self._depth = 0
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._migrate()

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            self._conn.close()
            raise LibraryTooNewError("The methodology library was created by a newer version of Papyrus.")
        if version < 1:
            self._conn.executescript("BEGIN;" + _SCHEMA + f"PRAGMA user_version={SCHEMA_VERSION}; COMMIT;")

    def close(self) -> None:
        with self.lock:
            self._conn.close()

    # ------------------------------------------------------------ basics
    @contextmanager
    def transaction(self):
        """All or nothing; nested use joins the outer transaction."""
        with self.lock:
            if self._depth == 0:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self._conn.execute("ROLLBACK")
                raise
            self._depth -= 1
            if self._depth == 0:
                self._conn.execute("COMMIT")

    def rows(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        with self.lock:
            return [dict(row) for row in self._conn.execute(sql, params)]

    def row(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        with self.lock:
            found = self._conn.execute(sql, params).fetchone()
        return dict(found) if found else None

    def run(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.transaction():
            return self._conn.execute(sql, params).rowcount

    def upsert(self, table: str, record: Dict[str, Any], key: str = "id") -> None:
        columns = list(record)
        updates = ", ".join(f"{c}=excluded.{c}" for c in columns if c != key)
        self.run(f"INSERT INTO {table}({', '.join(columns)}) VALUES({', '.join('?' * len(columns))}) "
                 f"ON CONFLICT({key}) DO UPDATE SET {updates}", [record[c] for c in columns])

    # ---------------------------------------------------------- settings
    def setting(self, key: str, default: str = "") -> str:
        found = self.row("SELECT value FROM settings WHERE key=?", (key,))
        return found["value"] if found else default

    def set_setting(self, key: str, value: str) -> None:
        self.upsert("settings", {"key": key, "value": str(value)}, "key")

    # ----------------------------------------------------- version content
    def store_content(self, version_id: str, blocks: Iterable[str], passages: Iterable[Dict[str, Any]]) -> int:
        """Replace a version's blocks and passages. Vectors of the old passages go with them."""
        with self.transaction():
            self.clear_content(version_id)
            self._conn.executemany("INSERT INTO blocks VALUES(?,?,?)",
                                   ((version_id, i, block) for i, block in enumerate(blocks)))
            count = 0
            for index, passage in enumerate(passages):
                cursor = self._conn.execute(
                    "INSERT INTO passages(id, version_id, idx, text, section, location, spans, role) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (passage["id"], version_id, index, passage["text"], _dump(passage["section"]),
                     _dump(passage["location"]), _dump(passage["spans"]), passage["role"]))
                self._conn.execute("INSERT INTO passage_fts(rowid, search_text) VALUES(?,?)",
                                   (cursor.lastrowid, passage["search_text"]))
                count += 1
            return count

    def clear_content(self, version_id: str) -> None:
        with self.transaction():
            self._conn.execute("DELETE FROM passage_fts WHERE rowid IN "
                               "(SELECT rowid FROM passages WHERE version_id=?)", (version_id,))
            for table in ("passages", "blocks", "vectors"):
                self._conn.execute(f"DELETE FROM {table} WHERE version_id=?", (version_id,))

    def block_texts(self, version_id: str) -> List[Dict[str, Any]]:
        return [json.loads(r["block"]) for r in
                self.rows("SELECT block FROM blocks WHERE version_id=? ORDER BY idx", (version_id,))]

    def passages(self, rowids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
        if not rowids:
            return {}
        marks = ",".join("?" * len(rowids))
        return {r["rowid"]: decode_passage(r) for r in
                self.rows(f"SELECT * FROM passages WHERE rowid IN ({marks})", list(rowids))}

    # ------------------------------------------------------------ search
    def lexical(self, match: str, version_ids: Sequence[str], limit: int, body_only: bool = True) -> List[Dict[str, Any]]:
        if not match or not version_ids:
            return []
        marks = ",".join("?" * len(version_ids))
        role = "AND p.role='body'" if body_only else ""
        return self.rows(
            f"SELECT p.rowid, p.version_id, bm25(passage_fts) AS rank FROM passage_fts "
            f"JOIN passages p ON p.rowid=passage_fts.rowid WHERE passage_fts MATCH ? "
            f"AND p.version_id IN ({marks}) {role} ORDER BY rank LIMIT ?", [match, *version_ids, limit])

    def vectors(self, version_ids: Sequence[str], identity: str) -> List[Dict[str, Any]]:
        if not version_ids:
            return []
        marks = ",".join("?" * len(version_ids))
        return self.rows(
            f"SELECT v.passage, v.vector FROM vectors v JOIN passages p ON p.rowid=v.passage "
            f"WHERE v.identity=? AND v.version_id IN ({marks}) AND p.role='body' ORDER BY v.passage",
            [identity, *version_ids])

    def missing_vectors(self, version_id: str, identity: str) -> List[Dict[str, Any]]:
        return self.rows(
            "SELECT p.rowid, f.search_text FROM passages p JOIN passage_fts f ON f.rowid=p.rowid "
            "WHERE p.version_id=? AND p.role='body' AND NOT EXISTS "
            "(SELECT 1 FROM vectors v WHERE v.passage=p.rowid AND v.identity=?) ORDER BY p.idx",
            (version_id, identity))

    def add_vectors(self, version_id: str, identity: str, items: Iterable[tuple]) -> None:
        with self.transaction():
            self._conn.executemany("INSERT OR REPLACE INTO vectors VALUES(?,?,?,?)",
                                   ((rowid, version_id, identity, blob) for rowid, blob in items))

    def drop_other_vectors(self, version_id: str, identity: str) -> None:
        self.run("DELETE FROM vectors WHERE version_id=? AND identity<>?", (version_id, identity))


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def decode_passage(row: Dict[str, Any]) -> Dict[str, Any]:
    return {**row, "section": json.loads(row["section"]), "location": json.loads(row["location"]),
            "spans": json.loads(row["spans"])}
