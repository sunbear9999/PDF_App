"""Move every reference to a source from one file path to another, in the caller's transaction.

Ids never change. Block, sentence and artifact ids may contain the old path as part of an opaque
string; they refer to each other, so they are left alone.
"""
from __future__ import annotations

import json
from typing import Any

from core.utils.file_ops import display_name

# (table, column holding the source's path)
_COLUMNS = (
    ("pdfs", "path"), ("sources", "path"), ("highlights", "doc_id"), ("nodes", "pdf_path"),
    ("doc_tags", "doc_id"), ("citations", "doc_id"), ("document_analyses", "doc_path"),
    ("analysis_evidence_quotes", "doc_path"),    ("video_transcripts", "path"), ("extraction_blocks", "doc_id"), ("extraction_results", "doc_id"),
    ("extraction_citation_index", "doc_id"), ("intelligence_artifacts", "source_path"),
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
    _rewrite_datasets(conn, old_path, new_path)


def _rewrite_datasets(conn: Any, old_path: str, new_path: str) -> None:
    if "provenance_json" not in _columns(conn, "data_dock_datasets"):
        return
    for dataset_id, raw in conn.execute("SELECT id, provenance_json FROM data_dock_datasets").fetchall():
        try:
            provenance = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(provenance, dict):
            continue
        changed = [key for key in ("source_path", "pdf_path") if provenance.get(key) == old_path]
        if changed:
            provenance.update(dict.fromkeys(changed, new_path))
            conn.execute("UPDATE data_dock_datasets SET provenance_json = ? WHERE id = ?",
                         (json.dumps(provenance, ensure_ascii=False), dataset_id))
