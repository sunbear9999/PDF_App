"""Which sources' passages are not (fully) searchable by meaning.

General terms compare passage vectors. A source whose Embeddings run failed part
way, or never ran, has passages with no vector; a source embedded before task
prefixes existed has *legacy* vectors whose cosines are not on the calibrated
scale (found while matching, see ``term_matching``). Both are reported so the
Reading list can say so and offer to re-embed, instead of silently finding less.
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional

from core.services.intelligence.embedding_identity import model_spellings

# Same types the Embeddings stage indexes (``artifact_embedding_service._EMBED_TYPES``).
EMBEDDED_TYPES = ("block", "sentence", "transcript_segment", "argument_unit", "summary", "table_row")
MIN_MISSING = 10                 # small differences come from rows the stage deliberately skips
MIN_MISSING_SHARE = 0.01


def missing_vectors(db, source_ids: Optional[Iterable[str]], model_name: str) -> Dict[str, int]:
    """``{source_id: passages without a complete vector from model_name}`` for clearly incomplete sources."""
    conn = getattr(db, "_conn", None)
    if conn is None:
        return {}
    wanted = set(source_ids) if source_ids is not None else None
    marks = ",".join("?" for _ in EMBEDDED_TYPES)
    try:
        eligible = dict(conn.execute(
            f"SELECT source_id, COUNT(*) FROM intelligence_artifacts WHERE artifact_type IN ({marks}) "
            "AND status='complete' AND COALESCE(review_state,'unreviewed') IN ('unreviewed','verified','corrected') "
            "AND TRIM(COALESCE(exact_text,''))<>'' AND source_id IS NOT NULL GROUP BY source_id",
            EMBEDDED_TYPES).fetchall())
        embedded = dict(conn.execute(
            "SELECT source_id, COUNT(*) FROM intelligence_artifact_embeddings WHERE embedding_ref_type='chroma' "
            "AND status='complete' AND model_name IN (?,?) GROUP BY source_id", model_spellings(model_name)).fetchall())
    except Exception:
        return {}
    result = {}
    for source_id, total in eligible.items():
        if wanted is not None and source_id not in wanted:
            continue
        missing = int(total) - int(embedded.get(source_id, 0))
        if missing >= MIN_MISSING and missing >= MIN_MISSING_SHARE * int(total):
            result[source_id] = missing
    return result
