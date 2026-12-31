"""Move every reference to a source from one file path to another, in the caller's transaction.

Ids never change. Block, sentence and artifact ids may contain the old path as part of an opaque
string; they refer to each other, so they are left alone.
"""
from __future__ import annotations

import json
from typing import Any

from core.models.ontology_model import EntityType
from core.utils.file_ops import display_name

# (table, column holding the source's path)
_COLUMNS = (
    ("pdfs", "path"), ("sources", "path"), ("highlights", "doc_id"), ("nodes", "pdf_path"),
    ("doc_tags", "doc_id"), ("citations", "doc_id"), ("document_analyses", "doc_path"),
    ("analysis_evidence_quotes", "doc_path"), ("video_transcripts", "path"), ("extraction_blocks", "doc_id"), ("extraction_results", "doc_id"),
    ("extraction_citation_index", "doc_id"), ("intelligence_artifacts", "source_path"),
)

# (table, column holding JSON that may name the source's path at any depth)
_JSON_COLUMNS = (
    ("metadata", "value"), ("highlights", "rect_coords"), ("media_assets", "metadata_json"),
    ("entities", "properties"), ("entities", "state"), ("relations", "properties"), ("view_entity_meta", "properties"),
    ("data_dock_datasets", "provenance_json"), ("data_dock_charts", "config_json"),
    ("todo_items", "link_json"), ("todo_items", "origin_json"),
    ("intelligence_artifacts", "metadata_json"), ("intelligence_artifacts", "locator_json"),
    ("intelligence_artifacts_fts", "metadata_json"),
    ("intelligence_artifact_revisions", "snapshot_json"), ("intelligence_artifact_proposals", "proposal_json"),
)


def _columns(conn: Any, table: str) -> set:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def rewrite(conn: Any, old_path: str, new_path: str) -> None:
    # The snapshot's checksum covers the path it was made under. Remember that path, or the
    # moved document would look changed and be extracted again under new ids.
    if "result_json" in _columns(conn, "extraction_results"):
        conn.execute(
            "UPDATE extraction_results SET result_json = json_set(result_json, '$.digest_doc_id', "
            "COALESCE(json_extract(result_json, '$.digest_doc_id'), ?)) "
            "WHERE doc_id = ? AND extractor_name = 'block_source_snapshot' AND json_valid(result_json)",
            (old_path, old_path))
    for table, column in _COLUMNS:
        if column in _columns(conn, table):
            conn.execute(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", (new_path, old_path))
    conn.execute("UPDATE sources SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                 (display_name(new_path), new_path))
    _rewrite_json(conn, old_path, new_path)


def _rewrite_json(conn: Any, old_path: str, new_path: str) -> None:
    """Paths inside saved anchors, chart records, card properties and history. Only a whole JSON string
    that is exactly the path is replaced, so ids and sentences that merely contain it stay as they are."""
    spellings = {json.dumps(prefix + old_path, ensure_ascii=plain): json.dumps(prefix + new_path, ensure_ascii=plain)
                 for prefix in ("", "path:") for plain in (True, False)}       # "path:" names a source in saved counts
    for table, column in _JSON_COLUMNS:
        if column not in _columns(conn, table):
            continue
        # The document's own card is found by its old path afterwards (GraphDB.rename_source_entity).
        others = f" AND entity_type != '{EntityType.SOURCE.value}'" if table == "entities" else ""
        for old, new in spellings.items():
            conn.execute(f"UPDATE {table} SET {column} = replace({column}, ?, ?) WHERE instr({column}, ?) > 0{others}",
                         (old, new, old))
