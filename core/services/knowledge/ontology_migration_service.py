"""One-time ontology v1 -> v2 migration of a project's graph tables.

* Reads ``ontology_schema_version`` from the project's ``metadata`` table.
* Below version 2 and holding graph rows: copies the whole project once to
  ``<project>.pre-ontology-v2.bak`` with sqlite's backup API, called on the shared
  ``ThreadSafeConnection`` under ``db_lock``. The target is a new file, never a second
  connection to the project file.
* Rewrites known legacy entity and relation types (``core.ontology.aliases``) inside one
  SAVEPOINT; any failure rolls every row back and leaves the version unset.
* Positions and collapsed state (``view_entity_meta``) are never touched. Unknown (plugin)
  types are left as they are.
* Stamps the version, so later opens do nothing. A fresh project is stamped without a backup.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import nullcontext
from typing import Any, Dict

from core.ontology.aliases import LEGACY_ENTITY_TYPES, LEGACY_RELATION_TYPES, normalize_entity, normalize_relation
from core.models.ontology_model import RelationType

ONTOLOGY_SCHEMA_VERSION = 2
VERSION_KEY = "ontology_schema_version"
BACKUP_SUFFIX = ".pre-ontology-v2.bak"
OPEN_BACKUP_ACTION = "ontology.open_backup_folder"
_SAVEPOINT = "ontology_v2_migration"


def _version(conn) -> int:
    row = conn.execute("SELECT value FROM metadata WHERE key = ?", (VERSION_KEY,)).fetchone()
    try:
        return int(row[0]) if row and row[0] not in (None, "") else 0
    except (TypeError, ValueError):
        return 0


def _table_exists(conn, name) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)).fetchone() is not None


def _needs_work(conn) -> bool:
    if not _table_exists(conn, "entities"):
        return False
    entity_types = tuple(sorted(LEGACY_ENTITY_TYPES))
    relation_types = tuple(sorted(LEGACY_RELATION_TYPES | {RelationType.FOLLOW_UP.value}))
    marks = lambda values: ",".join("?" for _ in values)
    entity = conn.execute(f"SELECT 1 FROM entities WHERE entity_type IN ({marks(entity_types)}) LIMIT 1", entity_types).fetchone()
    relation = conn.execute(f"SELECT 1 FROM relations WHERE relation_type IN ({marks(relation_types)}) LIMIT 1", relation_types).fetchone()
    return bool(entity or relation)


def _backup(conn, project_path: str) -> str:
    target_path = project_path + BACKUP_SUFFIX
    if os.path.exists(target_path):
        return target_path  # one copy only: the first, pre-migration state
    target = sqlite3.connect(target_path)
    try:
        conn.backup(target)
    finally:
        target.close()
    return target_path


def _load(value) -> Dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _rewrite(conn, registry) -> Dict[str, int]:
    counts = {"entities": 0, "relations": 0}
    for row_id, entity_type, raw in conn.execute("SELECT id, entity_type, properties FROM entities").fetchall():
        new_type, props, changed = normalize_entity(entity_type, _load(raw), registry)
        if changed:
            conn.execute("UPDATE entities SET entity_type = ?, properties = ? WHERE id = ?", (new_type, json.dumps(props), row_id))
            counts["entities"] += 1
    for row_id, relation_type, raw in conn.execute("SELECT id, relation_type, properties FROM relations").fetchall():
        new_type, props, changed = normalize_relation(relation_type, _load(raw), registry)
        if changed:
            conn.execute("UPDATE relations SET relation_type = ?, properties = ? WHERE id = ?", (new_type, json.dumps(props), row_id))
            counts["relations"] += 1
    return counts


def migrate_project(pm, *, notify_user: bool = True, registry=None) -> Dict[str, Any]:
    """Bring the open project to ontology v2. Safe to call on every open."""
    conn = getattr(pm, "_conn", None)
    report = {"already_current": False, "backup_path": None, "entities": 0, "relations": 0}
    if conn is None:
        return report
    if registry is None:
        from core.ontology.registry import OntologyRegistry
        registry = OntologyRegistry()
    with getattr(pm, "db_lock", None) or nullcontext():
        if _version(conn) >= ONTOLOGY_SCHEMA_VERSION:
            report["already_current"] = True
            return report
        if _needs_work(conn):
            report["backup_path"] = _backup(conn, pm.project_filepath)
            conn.execute(f"SAVEPOINT {_SAVEPOINT}")
            try:
                report.update(_rewrite(conn, registry))
                conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", (VERSION_KEY, str(ONTOLOGY_SCHEMA_VERSION)))
                conn.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
            except BaseException:
                conn.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
                conn.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
                raise
        else:
            conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", (VERSION_KEY, str(ONTOLOGY_SCHEMA_VERSION)))
    if notify_user and report["backup_path"]:
        _tell_user(report)
    return report


def _tell_user(report) -> None:
    from core.services.notifications import NotificationAction, current, notify
    service = current()
    folder = os.path.dirname(report["backup_path"])
    action = None
    if service is not None:
        def open_folder(payload):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(payload.get("folder", "")))
        service.register_action(OPEN_BACKUP_ACTION, open_folder, on_ui=True)
        action = NotificationAction("Open backup folder", OPEN_BACKUP_ACTION, {"folder": folder})
    notify(f"Workspace types updated ({report['entities']} nodes, {report['relations']} connections). "
           f"A copy of the project from before the update was saved next to it.", "info",
           key="ontology_v2_migrated", action=action)
