"""One-time repair of board cards saved before verification followed where a card came from.

Highlights, notes and cards the user made were stored as unverified, and project sources added from the
source list were stored as AI cards. Notes the assistant suggested were stored as if the user had written
them. Runs once per project, inside the schema transaction.
"""
from __future__ import annotations

FLAG = "card_verification_repaired"

_HIGHLIGHT = "COALESCE(NULLIF(json_extract(properties, '$.highlight_id'), ''), id)"
_ON_BOARD = "id IN (SELECT entity_id FROM view_entity_meta)"
_UNVERIFIED = "COALESCE(json_extract(state, '$.is_verified'), 1) = 0"
_NOT_AI = ("COALESCE(json_extract(state, '$.ai_generated'), 0) = 0 "
           "AND COALESCE(json_extract(state, '$.origin'), 'human') NOT IN ('ai', 'analysis_ai')")


def _has_table(cursor, name: str) -> bool:
    return cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _suggested_highlights(cursor) -> str:
    """SQL condition on ``{key}``: the highlight holds a note the assistant suggested."""
    condition = "{key} LIKE 'AINote|%'"
    if _has_table(cursor, "intelligence_artifacts"):
        condition += (" OR {key} IN (SELECT storage_ref_id FROM intelligence_artifacts "
                      "WHERE artifact_type='note' AND storage_ref_type='highlight_notes' "
                      "AND (json_extract(metadata_json, '$.assistant_lineage') IS NOT NULL "
                      "OR json_extract(metadata_json, '$.authored_by') = 'model'))")
    return f"({condition})"


def repair(cursor) -> None:
    if cursor.execute("SELECT 1 FROM metadata WHERE key=?", (FLAG,)).fetchone():
        return
    suggested = _suggested_highlights(cursor)
    cursor.execute(
        "UPDATE entities SET state=json_set(state, '$.ai_generated', json('true'), '$.origin', 'ai') "
        f"WHERE {_ON_BOARD} AND {_UNVERIFIED} AND {_NOT_AI} AND {suggested.format(key=_HIGHLIGHT)}")
    cursor.execute(
        "UPDATE entities SET state=json_set(state, '$.is_verified', json('true')) "
        f"WHERE {_ON_BOARD} AND {_UNVERIFIED} AND {_NOT_AI}")
    cursor.execute(
        "UPDATE entities SET state=json_set(state, '$.is_verified', json('true'), "
        "'$.ai_generated', json('false'), '$.origin', 'human') "
        f"WHERE entity_type='entity.source' AND {_UNVERIFIED} AND json_extract(state, '$.origin')='ai' "
        "AND origin_id IN (SELECT path FROM sources)")
    node_key = "COALESCE(NULLIF(highlight_id, ''), id)"
    cursor.execute("UPDATE nodes SET node_origin='ai' WHERE COALESCE(is_verified, 0)=0 "
                   f"AND COALESCE(node_origin, 'human')='human' AND {suggested.format(key=node_key)}")
    cursor.execute("UPDATE nodes SET is_verified=1 WHERE COALESCE(is_verified, 0)=0 "
                   "AND COALESCE(node_origin, 'human')='human'")
    cursor.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, '1')", (FLAG,))
