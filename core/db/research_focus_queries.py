"""Research focuses: the user's explicit "this matters to my research" marks.

A focus is a ``research_focus`` row in ``intelligence_entity_rules``, so it
survives re-extraction and never changes an entity's type:

* entity focus — ``target_artifact_id`` is the canonical entity, ``source_key``
  its normalised key and ``entity_type`` its type (used to find it again if the
  entity is rebuilt under a new id);
* concept focus — no entity: ``source_key`` is the normalised text and
  ``metadata.label`` the text as written ("voter turnout").

Reads and writes run on the caller's connection (``IntelligenceDB._conn``);
callers stay off the Qt thread.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

RULE_TYPE = "research_focus"
KIND_ENTITY, KIND_CONCEPT = "entity", "concept"
MAX_LABEL_CHARS = 160
# Expressions for queries over intelligence_artifacts aliased ``a``.
FOCUS_IDS_SQL = (f"SELECT target_artifact_id FROM intelligence_entity_rules "
                 f"WHERE rule_type='{RULE_TYPE}' AND target_artifact_id IS NOT NULL")


def concept_key(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row(record) -> Dict[str, Any]:
    rule_id, entity_type, source_key, target, metadata, created = record
    meta = json.loads(metadata or "{}")
    return {"rule_id": rule_id, "kind": KIND_ENTITY if target else KIND_CONCEPT,
            "entity_type": entity_type or "", "key": source_key or "", "target_artifact_id": target or "",
            "label": meta.get("label") or source_key or "", "threshold": meta.get("threshold"),
            "created_at": created or ""}


def list_focuses(conn) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT rule_id, entity_type, source_key, target_artifact_id, metadata_json, created_at "
        "FROM intelligence_entity_rules WHERE rule_type=? ORDER BY created_at, rule_id", (RULE_TYPE,)).fetchall()
    return [_row(record) for record in rows]


def find_entity_focus(conn, artifact_id: str) -> Optional[Dict[str, Any]]:
    record = conn.execute(
        "SELECT rule_id, entity_type, source_key, target_artifact_id, metadata_json, created_at "
        "FROM intelligence_entity_rules WHERE rule_type=? AND target_artifact_id=?", (RULE_TYPE, artifact_id)).fetchone()
    return _row(record) if record else None


def add_entity_focus(conn, artifact_id: str, key: str, entity_type: str, label: str) -> str:
    existing = find_entity_focus(conn, artifact_id)
    if existing:
        return existing["rule_id"]
    rule_id = f"focus:{uuid.uuid4().hex[:16]}"
    conn.execute(
        "INSERT INTO intelligence_entity_rules(rule_id, rule_type, entity_type, source_key, target_artifact_id, "
        "metadata_json, created_at) VALUES (?,?,?,?,?,?,?)",
        (rule_id, RULE_TYPE, entity_type or None, key or None, artifact_id,
         json.dumps({"label": str(label or "")[:MAX_LABEL_CHARS]}), _now()))
    return rule_id


def find_concept_focus(conn, text: str) -> Optional[Dict[str, Any]]:
    record = conn.execute(
        "SELECT rule_id, entity_type, source_key, target_artifact_id, metadata_json, created_at "
        "FROM intelligence_entity_rules WHERE rule_type=? AND target_artifact_id IS NULL AND source_key=?",
        (RULE_TYPE, concept_key(text))).fetchone()
    return _row(record) if record else None


def add_concept_focus(conn, text: str, threshold: Optional[float] = None) -> str:
    key = concept_key(text)
    record = conn.execute(
        "SELECT rule_id FROM intelligence_entity_rules WHERE rule_type=? AND target_artifact_id IS NULL AND source_key=?",
        (RULE_TYPE, key)).fetchone()
    meta = {"label": re.sub(r"\s+", " ", str(text)).strip()[:MAX_LABEL_CHARS], "threshold": threshold}
    if record:
        conn.execute("UPDATE intelligence_entity_rules SET metadata_json=? WHERE rule_id=?", (json.dumps(meta), record[0]))
        return record[0]
    rule_id = f"focus:{uuid.uuid4().hex[:16]}"
    conn.execute(
        "INSERT INTO intelligence_entity_rules(rule_id, rule_type, entity_type, source_key, target_artifact_id, "
        "metadata_json, created_at) VALUES (?,?,NULL,?,NULL,?,?)", (rule_id, RULE_TYPE, key, json.dumps(meta), _now()))
    return rule_id


def retarget(conn, rule_id: str, artifact_id: str) -> None:
    """Point an entity focus at the entity its old target was merged into or rebuilt as."""
    conn.execute("UPDATE intelligence_entity_rules SET target_artifact_id=? WHERE rule_id=? AND rule_type=?",
                 (artifact_id, rule_id, RULE_TYPE))


def delete_focus(conn, rule_id: str) -> int:
    return conn.execute("DELETE FROM intelligence_entity_rules WHERE rule_id=? AND rule_type=?",
                        (rule_id, RULE_TYPE)).rowcount


def delete_entity_focuses(conn, artifact_id: str) -> int:
    """Every focus on this entity (two focuses can meet on one entity after a merge)."""
    return conn.execute("DELETE FROM intelligence_entity_rules WHERE rule_type=? AND target_artifact_id=?",
                        (RULE_TYPE, artifact_id)).rowcount


def bind_concept(conn, rule_id: str, artifact_id: str, key: str, entity_type: str) -> None:
    """Turn a concept focus into an entity focus once an entity of that name exists."""
    conn.execute("UPDATE intelligence_entity_rules SET target_artifact_id=?, source_key=?, entity_type=? "
                 "WHERE rule_id=? AND rule_type=? AND target_artifact_id IS NULL",
                 (artifact_id, key or None, entity_type or None, rule_id, RULE_TYPE))


def entities_named(conn, text: str) -> List[str]:
    """Live canonical entities whose name or an alias is ``text`` (any case), most mentioned first."""
    rows = conn.execute(
        "SELECT a.artifact_id FROM intelligence_artifacts a WHERE a.artifact_type='entity' AND a.source_id IS NULL "
        "AND a.status='complete' AND COALESCE(a.review_state,'unreviewed') IN ('unreviewed','verified','corrected') "
        "AND (lower(a.exact_text)=lower(?) OR EXISTS (SELECT 1 FROM json_each(a.metadata_json, '$.aliases') j "
        "WHERE lower(j.value)=lower(?))) "
        "ORDER BY CAST(json_extract(a.metadata_json, '$.mention_count') AS INTEGER) DESC, a.artifact_id",
        (text, text)).fetchall()
    return [row[0] for row in rows]
