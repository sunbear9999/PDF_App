"""Indexed, source-local smart-link observations. Called on a worker."""
import json


def sources(db, source_id, pages):
    if not db._conn or not pages:
        return []
    placeholders = ",".join("?" for _ in pages)
    rows = db._conn.execute(
        "SELECT artifact_id,source_id,locator_json,metadata_json FROM intelligence_artifacts "
        "WHERE source_id=? AND json_extract(locator_json,'$.page') IN (" + placeholders + ") "
        "AND artifact_type IN ('note_reference','in_text_citation','toc_entry','cross_reference') "
        "AND status='complete' AND review_state NOT IN ('rejected','superseded')",
        (source_id, *pages)).fetchall()
    return [{"artifact_id": r[0], "source_id": r[1], "locator": json.loads(r[2] or "{}")}
            for r in rows if not json.loads(r[3] or "{}").get("migration_conflict")]


def cited_sources(db, source_id, pages):
    """Citations on these pages whose authority is another source's own citation: a judgment in
    the project citing another judgment in the project ("[2025] SDSC 9")."""
    if not db._conn or not pages:
        return []
    placeholders = ",".join("?" for _ in pages)
    cites = db._conn.execute(
        "SELECT artifact_id,locator_json,json_extract(metadata_json,'$.authority') FROM intelligence_artifacts "
        "WHERE source_id=? AND artifact_type='in_text_citation' AND json_extract(locator_json,'$.page') IN ("
        + placeholders + ") AND status='complete' AND review_state NOT IN ('rejected','superseded') "
        "AND json_extract(metadata_json,'$.authority') IS NOT NULL "
        "AND COALESCE(json_extract(metadata_json,'$.self_citation'),0)=0", (source_id, *pages)).fetchall()
    keys = sorted({row[2] for row in cites})
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    owners = {}
    for key, artifact_id, owner, locator, text, title, path in db._conn.execute(
            "SELECT json_extract(a.metadata_json,'$.authority'),a.artifact_id,a.source_id,a.locator_json,"
            "json_extract(a.metadata_json,'$.context_text'),s.title,s.path FROM intelligence_artifacts a "
            "JOIN sources s ON s.id=a.source_id WHERE a.artifact_type='in_text_citation' AND a.status='complete' "
            "AND json_extract(a.metadata_json,'$.self_citation')=1 AND a.source_id<>? "
            "AND json_extract(a.metadata_json,'$.authority') IN (" + marks + ")", (source_id, *keys)):
        owners.setdefault(key, []).append({"artifact_id": artifact_id, "source_id": owner, "title": title or path,
                                           "locator": json.loads(locator or "{}"), "preview": text or ""})
    return [{"artifact_id": r[0], "source_id": source_id, "locator": json.loads(r[1] or "{}"),
             "cited": owners[r[2]]} for r in cites if len(owners.get(r[2], [])) == 1]


def entity_mentions(db, source_id, pages):
    """Entity mentions on these pages (sentence-relative offsets; see mention_coordinates)."""
    if not db._conn or not pages:
        return []
    placeholders = ",".join("?" for _ in pages)
    rows = db._conn.execute(
        "SELECT artifact_id,parent_artifact_id,locator_json,metadata_json,exact_text FROM intelligence_artifacts "
        "WHERE source_id=? AND artifact_type='entity_mention' AND json_extract(locator_json,'$.page') IN ("
        + placeholders + ") AND status='complete' AND review_state NOT IN ('rejected','superseded')",
        (source_id, *pages)).fetchall()
    return [{"artifact_id": r[0], "parent_artifact_id": r[1], "locator": json.loads(r[2] or "{}"),
             "metadata": json.loads(r[3] or "{}"), "exact_text": r[4]} for r in rows]


def entity_positions(db, source_id, canonical_ids):
    """Ids and positions of this source's mentions of these entities (no full rows: a frequent
    name has thousands of mentions)."""
    if not db._conn or not canonical_ids:
        return []
    placeholders = ",".join("?" for _ in canonical_ids)
    rows = db._conn.execute(
        "SELECT artifact_id,parent_artifact_id,locator_json FROM intelligence_artifacts "
        "WHERE parent_artifact_id IN (" + placeholders + ") AND source_id=? AND +artifact_type='entity_mention' "
        "AND +status='complete' AND review_state NOT IN ('rejected','superseded')",
        (*canonical_ids, source_id)).fetchall()
    return [{"artifact_id": r[0], "parent_artifact_id": r[1], "locator": json.loads(r[2] or "{}")} for r in rows]
