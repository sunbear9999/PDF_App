"""Merge suggestions by meaning: entities whose indexed names are close in the entity index.

The name-rule suggestions (``merge_suggestions``) find the same name, one name
inside another, initials and close spelling. This mode instead asks the entity
index (``EntityIndexService``, cosine over "name (type); also aliases") for the
nearest names of the same type, at or above ``similarity_defaults.MERGE``. It
finds synonyms and translations the rules cannot ("Crow Nation" / "Crow Tribe"),
and it can also pair different people of the same field, so it only suggests:
the user still decides, and "Keep separate" and existing hierarchy or
connection decisions are respected exactly as in the name-rule mode.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core.services.intelligence import similarity_defaults
from core.services.intelligence.entity_review import key

MODE_NAMES = "names"
MODE_MEANING = "meaning"
MODES = (MODE_NAMES, MODE_MEANING)
MAX_POOL = 400           # most-mentioned entities queried for the project-wide queue
NEIGHBOURS = 5
_CACHE: Dict[tuple, list] = {}


def reason(score: float) -> str:
    return f"Similar meaning (cosine {score:.2f})"


def unavailable_reason(index) -> str:
    """Why meaning mode cannot run, or "" when it can."""
    if index is None or not index.available():
        return "Meaning-based suggestions need the embedding model (AI Setup) and an open project."
    if not index.has_vectors():
        return "Entity names are not indexed yet: run Entity embeddings (Processing → Run missing)."
    return ""


def suggest(service, index, entity_id: str, limit: int = 15) -> List[Dict[str, Any]]:
    """Same-type entities near ``entity_id`` in meaning, best first (same shape as name-rule suggestions)."""
    db = service.db
    row = db.get_artifact(entity_id)
    if not row or row.get("artifact_type") != "entity" or unavailable_reason(index):
        return []
    kind = (row.get("metadata") or {}).get("entity_type") or "UNKNOWN"
    near = index.similar_to(entity_id, top_k=limit * 2, threshold=similarity_defaults.MERGE, entity_types=[kind])
    rows = {r["artifact_id"]: r for r in db.list_artifacts_by_ids([n["artifact_id"] for n in near])}
    blocked = _kept_apart(db, kind, key(row))
    related = _related(db)
    found = []
    for item in near:
        other = rows.get(item["artifact_id"])
        if not other or key(other) in blocked or tuple(sorted((entity_id, other["artifact_id"]))) in related:
            continue
        found.append({"row": other, "score": float(item["similarity"]), "reason": reason(float(item["similarity"]))})
    return found[:limit]


def pairs(service, index) -> List[Dict[str, Any]]:
    """Project-wide suggested pairs by meaning, best first; cached per knowledge revision."""
    from core.db.intelligence_artifact_queries import revision_token
    from core.services.intelligence.merge_suggestions import _pair
    db = service.db
    if unavailable_reason(index):
        return []
    token = (id(db), revision_token(db), len(db.list_artifact_embeddings("__project__")))
    if token in _CACHE:
        return _CACHE[token]
    seen, found = set(), []
    for row in _pool(db):
        kind = (row.get("metadata") or {}).get("entity_type") or "UNKNOWN"
        for item in suggest(service, index, row["artifact_id"], limit=NEIGHBOURS):
            pair = tuple(sorted((row["artifact_id"], item["row"]["artifact_id"])))
            if pair in seen:
                continue
            seen.add(pair)
            found.append(_pair(row, item["row"], (item["score"], item["reason"])))
            found[-1]["entity_type"] = kind
    found.sort(key=lambda p: (-p["score"], -p["mentions"]))
    _CACHE.clear()
    _CACHE[token] = found
    return found


def _pool(db) -> List[Dict[str, Any]]:
    import json
    from core.models.entity_categories import MEASURE_TYPES
    rows = db._conn.execute(
        "SELECT artifact_id FROM intelligence_artifacts WHERE artifact_type='entity' AND status='complete' "
        "AND source_id IS NULL AND review_state IN ('unreviewed','verified','corrected') "
        "AND COALESCE(json_extract(metadata_json,'$.entity_type'),'') NOT IN (SELECT value FROM json_each(?)) "
        "ORDER BY CAST(COALESCE(json_extract(metadata_json,'$.mention_count'),0) AS INTEGER) DESC LIMIT ?",
        (json.dumps(sorted(MEASURE_TYPES)), MAX_POOL)).fetchall()
    return db.list_artifacts_by_ids([r[0] for r in rows])


def _kept_apart(db, kind, source_key):
    from core.services.intelligence.merge_suggestions import _kept_apart as kept
    return kept(db, kind, source_key)


def _related(db):
    from core.services.intelligence.entity_hierarchy import decided_pairs
    return decided_pairs(db)
