"""Names the user declared as entities, and the reads that look a selection up.

A declared name is a row of ``intelligence_entity_rules`` with rule type
``user_name``: the user's decision, never written by a stage, so the Entities
stage can read it without feeding on its own output. Rows are cached per
connection and dropped on every write through this module. An entry holds its
connection, so a later project's connection can never reuse its id.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Tuple

RULE_TYPE = "user_name"
MATCH_LIMIT = 8               # distinct entities a selection can name; more is not a name
CACHED_CONNECTIONS = 4        # projects opened in one session; older entries are dropped
_CURRENT = ("AND status='complete' AND review_state NOT IN ('rejected','superseded') ")
_CACHE: Dict[int, Tuple[Any, List[Dict[str, Any]]]] = {}     # id(connection) -> (connection, names)


def declared_names(conn) -> List[Dict[str, Any]]:
    entry = _CACHE.get(id(conn))
    cached = entry[1] if entry and entry[0] is conn else None
    if cached is None:
        rows = conn.execute(
            "SELECT rule_id, entity_type, source_key, metadata_json, created_at FROM intelligence_entity_rules "
            "WHERE rule_type=? ORDER BY created_at, rule_id", (RULE_TYPE,)).fetchall()
        cached = [{"rule_id": r[0], "entity_type": r[1], "key": r[2], "metadata": json.loads(r[3] or "{}"),
                   "created_at": r[4]} for r in rows]
        while len(_CACHE) >= CACHED_CONNECTIONS:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[id(conn)] = (conn, cached)
    return [dict(row, metadata=dict(row["metadata"])) for row in cached]


def forget_cache(conn) -> None:
    _CACHE.pop(id(conn), None)


def delete_declared_name(conn, rule_id: str) -> int:
    cur = conn.execute("DELETE FROM intelligence_entity_rules WHERE rule_id=? AND rule_type=?", (rule_id, RULE_TYPE))
    forget_cache(conn)
    return int(cur.rowcount or 0)


def entities_with_keys(conn, keys: Iterable[str]) -> List[Dict[str, Any]]:
    """(canonical id, mentions, sources) for current mentions whose key is one of ``keys``."""
    keys = sorted({k for k in keys if k})
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    rows = conn.execute(
        "SELECT parent_artifact_id, COUNT(*), COUNT(DISTINCT source_id) FROM intelligence_artifacts "
        f"WHERE normalized_key IN ({marks}) AND artifact_type='entity_mention' {_CURRENT}"
        "AND parent_artifact_id IS NOT NULL GROUP BY parent_artifact_id ORDER BY 2 DESC LIMIT ?",
        (*keys, MATCH_LIMIT)).fetchall()
    return [{"artifact_id": r[0], "mentions": int(r[1]), "sources": int(r[2])} for r in rows]


def entities_with_surface(conn, source_id: str, surface: str) -> List[str]:
    """Canonical ids of this source's current mentions written exactly as ``surface`` (any case)."""
    if not source_id or not surface:
        return []
    rows = conn.execute(
        "SELECT DISTINCT parent_artifact_id FROM intelligence_artifacts WHERE source_id=? "
        f"AND artifact_type='entity_mention' {_CURRENT}AND lower(exact_text)=lower(?) "
        "AND parent_artifact_id IS NOT NULL LIMIT ?", (source_id, surface, MATCH_LIMIT)).fetchall()
    return [r[0] for r in rows]


def sources_containing(conn, text: str) -> List[str]:
    """Sources whose current sentences or transcript segments contain ``text`` (any case)."""
    if not text:
        return []
    rows = conn.execute(
        "SELECT DISTINCT source_id FROM intelligence_artifacts "
        "WHERE artifact_type IN ('sentence','transcript_segment') AND status='complete' "
        "AND source_id IS NOT NULL AND instr(lower(exact_text), lower(?)) > 0", (text,)).fetchall()
    return sorted(r[0] for r in rows)
