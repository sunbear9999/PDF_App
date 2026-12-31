"""
ArtifactEmbeddingService — embed real knowledge artifacts into the vector index.

This is what makes semantic search and the artifact store *fuse*. It embeds
sentence + section/doc-summary artifacts into the SAME ChromaDB collection the
document chunks live in (`pdf_workspace`), but keyed by each artifact's real
`intelligence_artifacts` id. Because HybridRetrievalService._vector_search reads
`metadata["artifact_id"]` and RRF fuses on that id, these vector hits now
reinforce the structured / keyword / entity signals for the same segment
instead of sitting in a disjoint id space.

Blocks are the coarse breadth tier and sentences etc. add precision. This is
the only indexing path: ingestion, the Research Assistant and the old
LocalLLMManager.index_documents chunk indexer no longer embed anything.

Deterministic, batched, status-tracked (`intelligence_artifact_embeddings`).
No new vector store, no new deps — reuses `llm_manager.get_batch_embeddings`.

A text longer than the model can read is stored in parts (``vector_parts``), never
shortened. A text the model refuses costs only itself: the others of its batch are
saved, and the report names it. "Complete" means the index was read back and holds
every eligible item with all its parts.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.models.intelligence_models import ModelRole
from core.backends.embedding_errors import EmbeddingError, EmbeddingTextTooLong
from core.registries.embedding_profile_registry import profile_for
from core.services.ai.embedding_batches import CHARS_PER_TOKEN, DEFAULT_TOKEN_LIMIT, SPLIT_VERSION, embed_each, embed_parts
from core.services.intelligence import vector_parts
from core.services.intelligence.embedding_identity import (
    VECTOR_CURRENT, embedding_input_hash, embedding_text, same_model, validate_vectors, vector_state)

# Canonical breadth and precision tiers. Every vector carries a real artifact
# id; there is no second undocumented document-chunk indexing path.
_EMBED_TYPES = (
    "block", "sentence", "transcript_segment", "argument_unit", "summary",
    "table_row",  # data-file rows (CSV/XLSX) are retrievable by meaning too
    "citation_entry",  # embedded by title, so cited works are found by topic
)
_BATCH = 64
_SNAPSHOT_RESTARTS = 3
_MAX_NAMED = 3


@dataclass
class EmbeddingReport:
    """What one run did. ``complete`` only when the index holds every eligible item."""
    eligible: int = 0
    made: int = 0
    in_parts: int = 0
    refused: Dict[str, str] = field(default_factory=dict)      # artifact id -> reason
    missing: List[str] = field(default_factory=list)           # still not in the index, whatever the reason
    cancelled: bool = False
    note: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.eligible) and not self.missing and not self.cancelled and not self.note

    def problem(self) -> str:
        if self.note or self.complete:
            return self.note
        if not self.eligible:
            return "There is no text to index yet. Check that parsing is complete."
        reasons = "; ".join(f"{name}: {why}" for name, why in list(self.refused.items())[:_MAX_NAMED])
        more = f" (and {len(self.refused) - _MAX_NAMED} more)" if len(self.refused) > _MAX_NAMED else ""
        return (f"{len(self.missing)} of {self.eligible} passages are not in the search index; the others are. "
                + (reasons + more if reasons else "The index did not keep them; run Embeddings again."))


class ArtifactEmbeddingService:
    def __init__(self, project_manager=None, llm_manager=None, model_role_service=None) -> None:
        self.project_manager = project_manager
        self.llm_manager = llm_manager
        self.model_role_service = model_role_service

    @property
    def _db(self):
        return getattr(self.project_manager, "db_intelligence", None)

    def embed_source(self, source_id: str, cancel_check=None) -> int:
        """Passages in the index, or 0 when the source is not completely indexed."""
        report = self.index_source(source_id, cancel_check)
        return report.eligible if report.complete else 0

    def index_source(self, source_id: str, cancel_check=None) -> EmbeddingReport:
        """Stream eligible artifacts in small batches and say what could not be indexed.

        ``cancel_check`` is polled between batches so closing the app or
        cancelling the job stops within one batch instead of after the book.
        Another stage writing to the source mid-pass invalidates the paged read;
        the pass then restarts (vectors already made are reused by hash) instead
        of failing with part of the book unindexed."""
        from core.db.intelligence_artifact_queries import ArtifactSnapshotChanged
        for attempt in range(_SNAPSHOT_RESTARTS + 1):
            try:
                return self._embed_pass(source_id, cancel_check or (lambda: False))
            except ArtifactSnapshotChanged:
                if attempt == _SNAPSHOT_RESTARTS:
                    raise
        return EmbeddingReport()

    def coverage(self, source_id: str) -> EmbeddingReport:
        """Read-only: what the index holds of a source, checked against the index and not only the ledger."""
        report, collection = EmbeddingReport(), getattr(self.llm_manager, "collection", None)
        if self._db is None or collection is None:
            return EmbeddingReport(note="The search index is not open.")
        ids = [row["artifact_id"] for row in self._eligible(source_id)]
        report.eligible, report.missing = len(ids), self._missing(collection, source_id, ids)
        return report

    def _eligible(self, source_id: str):
        from core.models.intelligence_models import ArtifactQuery, SourceScope
        query = ArtifactQuery(source_scope=SourceScope(source_ids=[source_id]),
            artifact_types=list(_EMBED_TYPES), statuses=["complete"],
            review_states=["unreviewed", "verified", "corrected"], current_only=True)
        return (row for row in self._db.iter_artifacts(query) if embedding_text(row).strip())

    @staticmethod
    def _missing(collection, source_id: str, ids: List[str]) -> List[str]:
        present = vector_parts.present_ids(collection, ids) - vector_parts.broken_items(collection, source_id)
        return [identity for identity in ids if identity not in present]

    def _embed_pass(self, source_id: str, cancelled) -> EmbeddingReport:
        from itertools import islice
        lm, db = self.llm_manager, self._db
        collection = getattr(lm, "collection", None)
        if db is None or not lm or not getattr(lm, "ai_enabled", False) or collection is None:
            return EmbeddingReport(note="No embedding model or search index is available.")
        source = self._source_by_id(source_id) or {}
        model_name = self._embedding_model_name()
        report, eligible_ids = EmbeddingReport(), []
        split, broken = vector_parts.split_items(collection, source_id), vector_parts.broken_items(collection, source_id)
        iterator = self._eligible(source_id)
        while batch := list(islice(iterator, _BATCH)):
            if cancelled():
                report.cancelled = True
                return report
            eligible_ids += [row["artifact_id"] for row in batch]
            pending = self._pending_batch(batch, model_name, collection, broken)
            if pending:
                self._embed_batch(pending, source_id, source, model_name, collection, split, report, cancelled)
        self._drop_stale(collection, source_id, set(eligible_ids), split)
        report.eligible, report.missing = len(eligible_ids), self._missing(collection, source_id, eligible_ids)
        report.cancelled = cancelled()
        return report

    def _drop_stale(self, collection, source_id, eligible, split) -> None:
        gone = [item["artifact_id"] for item in self._db.list_artifact_embeddings(source_id)
                if item["artifact_id"] not in eligible]
        if gone:
            collection.delete(ids=[vector for identity in gone for vector in split.get(identity, [identity])])
            self._db.delete_artifact_embeddings(gone)

    def _pending_batch(self, batch, model_name, collection, broken=frozenset()):
        pending, reusable = [], []
        for row in batch:
            input_hash = embedding_input_hash(model_name, row)
            row = {**row, "embedding_input_hash": input_hash}
            existing = self._db.get_artifact_embedding(row["artifact_id"])
            if (existing and existing.get("status") == "complete"
                    and same_model(existing.get("model_name"), model_name)
                    and vector_state(existing, row) == VECTOR_CURRENT and row["artifact_id"] not in broken):
                reusable.append(row)
            else:
                pending.append(row)
        present = vector_parts.present_ids(collection, [row["artifact_id"] for row in reusable])
        # Earlier versions let the server shorten long texts without a word: make those vectors again.
        doubtful = [row["artifact_id"] for row in reusable if len(embedding_text(row)) > self._sure_to_fit()]
        if doubtful:
            present -= set(doubtful) - vector_parts.checked_whole(collection, doubtful)
        pending.extend(row for row in reusable if row["artifact_id"] not in present)
        return pending

    def _token_limit(self) -> int:
        limit = getattr(self.llm_manager, "embedding_token_limit", None)
        value = limit() if callable(limit) else 0
        return value if isinstance(value, int) and value > 0 else DEFAULT_TOKEN_LIMIT

    def _sure_to_fit(self) -> int:
        return self._token_limit() * CHARS_PER_TOKEN

    def _embed_batch(self, batch, source_id, source, model_name, collection, split, report, cancelled) -> None:
        """Index what can be indexed; whatever the model refuses is named in the report."""
        prepare, request = profile_for(model_name).document, self.llm_manager.get_batch_embeddings
        whole = []
        for row, outcome in zip(batch, embed_each(request, [prepare(embedding_text(row)) for row in batch], cancelled)):
            if cancelled():
                break
            if isinstance(outcome, EmbeddingTextTooLong):
                try:
                    parts = embed_parts(request, embedding_text(row), prepare, self._token_limit(), cancelled)
                except EmbeddingError as exc:
                    outcome = exc
                else:
                    self._store([(row, parts)], source_id, source, model_name, collection, split)
                    report.in_parts, report.made = report.in_parts + 1, report.made + 1
                    continue
            if isinstance(outcome, EmbeddingError):
                report.refused[row["artifact_id"]] = str(outcome)
            else:
                whole.append((row, [(None, outcome)]))
        if whole:
            self._store(whole, source_id, source, model_name, collection, split)
            report.made += len(whole)

    def _store(self, items, source_id, source, model_name, collection, split) -> None:
        """Write vectors, then their ledger rows. ``items``: [(row, [(Part or None, vector)])]."""
        flat = [(row, part, vector, index, len(parts)) for row, parts in items for index, (part, vector) in enumerate(parts)]
        dimension = validate_vectors([vector for _r, _p, vector, _i, _n in flat], len(flat))
        ids, texts, metadata = [], [], []
        for row, part, _vector, index, count in flat:
            text, meta = embedding_text(row), self._vector_metadata(row, source_id, source, model_name, dimension)
            if part is not None:
                meta.update(vector_parts.part_metadata(part, index, count, row.get("locator") or {}, len(text)))
            ids.append(vector_parts.part_id(row["artifact_id"], index))
            texts.append(text if part is None else part.text)
            metadata.append(meta)
        old = [vector for row, _parts in items for vector in split.get(row["artifact_id"], [])]
        try:
            if old:
                collection.delete(ids=old)      # it may have had more parts before
            collection.upsert(documents=texts, embeddings=[entry[2] for entry in flat], metadatas=metadata, ids=ids)
        except Exception as exc:
            raise RuntimeError(
                f"Vector index update failed for embedding model '{model_name}' ({dimension} dimensions): {exc}. "
                "Rebuild the vector index when changing to a model with different dimensions."
            ) from exc
        for row, _parts in items:
            self._db.upsert_artifact_embedding(row["artifact_id"], {
                "source_id": source_id, "embedding_ref_type": "chroma", "embedding_ref_id": row["artifact_id"],
                "status": "complete", "model_role": ModelRole.EMBEDDING.value,
                "model_name": model_name, "input_hash": row["embedding_input_hash"],
            })

    @staticmethod
    def _vector_metadata(row, source_id, source, model_name, dimension):
        locator, retrieval_meta = row.get("locator") or {}, row.get("metadata") or {}
        meta = {**{key: value for key, value in retrieval_meta.items() if isinstance(value, (str, int, float, bool))},
            **{f"tag_{tag}": True for tag in retrieval_meta.get("tags") or []},
            "embedding_dimension": dimension, "artifact_id": row["artifact_id"],
            "artifact_type": row.get("artifact_type") or "", "storage_ref_type": "chroma",
            "storage_ref_id": row["artifact_id"],
            "doc_name": os.path.basename(source.get("path") or "") or source_id,
            "doc_id": source.get("path") or source_id, "source_id": source_id,
            "source_type": source.get("source_type") or "",
            "page": _scalar(locator.get("page")),
            "start": _scalar(locator.get("char_start") if locator.get("char_start") is not None else locator.get("start")),
            "end": _scalar(locator.get("char_end") if locator.get("char_end") is not None else locator.get("end")),
            "section_path": " > ".join(str(part) for part in row.get("section_path") or []),
            "class_label": retrieval_meta.get("argument_role") or retrieval_meta.get("class_label") or "",
            "model_role": ModelRole.EMBEDDING.value, "model_name": model_name, "split_version": SPLIT_VERSION,
        }
        return {key: value for key, value in meta.items() if value is not None}

    def _embedding_model_name(self) -> str:
        if self.model_role_service:
            try:
                return self.model_role_service.resolve_role(ModelRole.EMBEDDING.value) or ""
            except Exception:
                pass
        return getattr(self.llm_manager, "embedding_model", "") or ""

    def _source_by_id(self, source_id: str) -> Optional[Dict[str, Any]]:
        pm = self.project_manager
        if not pm:
            return None
        for source in pm.list_sources(include_removed=True):
            if source.get("id") == source_id or source.get("path") == source_id:
                return source
        return None


def _scalar(value):
    """Chroma metadata only accepts str/int/float/bool; drop anything else."""
    if isinstance(value, (str, int, float, bool)):
        return value
    return None
