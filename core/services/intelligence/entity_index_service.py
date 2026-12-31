"""Entity names in the vector index, kept in step with the entities by reconciliation.

Every current canonical entity (and every item a registered item source adds,
such as research-focus concepts) is embedded as ``"name (type); also alias, …"``
into the ``papyrus_entities`` Chroma collection (cosine space), keyed by its
artifact id, with a ledger row in ``intelligence_artifact_embeddings``
(``source_id="__project__"``, ``embedding_ref_type="chroma_entities"``).

``sync`` does not depend on knowing what changed: it compares the current
entities with the ledger, embeds what is new or renamed, and deletes vectors of
entities that were merged away, retired, rejected or removed. Any code path that
changes entities (re-extraction, merges, review edits, undo, saved names) is
covered by running it: the ``entity_embeddings`` stage runs it after Entity
linking, and ``request_sync`` (debounced, background thread) runs it after
review decisions. Query results are re-checked against the database, so a
vector that is stale for a moment is never shown.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.models.entity_categories import type_label
from core.models.intelligence_models import ArtifactQuery, ModelRole
from core.registries.embedding_profile_registry import profile_for
from core.services.intelligence.embedding_identity import embedding_input_hash, same_model, validate_vectors
from core.services.intelligence.vector_similarity import query_embedding, stored_vector

PROJECT_SCOPE = "__project__"
REF_TYPE = "chroma_entities"
BATCH = 64
MAX_ALIASES = 6
SYNC_DELAY_S = 2.0
_LIVE_REVIEW = ["unreviewed", "verified", "corrected"]
SYNC_AFTER_STAGES = {"entities", "entity_linking"}
SYNC_AFTER_EVENTS = {"knowledge_reviewed", "artifact_reviewed", "research_focus_changed"}

Item = Tuple[str, Dict[str, Any]]          # (vector text, metadata)
# The words indexed for a type. They are part of what stored vectors were made from, so they stay as
# they are when the label people see changes; otherwise every such name would be indexed again.
INDEXED_TYPE_WORDS = {"ORG": "organisation"}


def entity_text(row: Dict[str, Any]) -> str:
    meta = row.get("metadata") or {}
    name = str(row.get("exact_text") or "").strip()
    aliases = [a for a in (meta.get("aliases") or []) if str(a).strip() and a != name][:MAX_ALIASES]
    kind = meta.get("entity_type")
    text = f"{name} ({INDEXED_TYPE_WORDS.get(str(kind or '').upper()) or type_label(kind).lower()})"
    return f"{text}; also {', '.join(aliases)}" if aliases else text


class EntityIndexService:
    manages_project_locks = True      # each statement locks itself; embedding happens between them

    def __init__(self, project_manager: Any = None, llm_manager: Any = None, model_role_service: Any = None) -> None:
        self.project_manager = project_manager
        self.llm_manager = llm_manager
        self.model_role_service = model_role_service
        self._item_sources: Dict[str, Callable[[Any], Dict[str, Item]]] = {}
        self._sync_lock = threading.Lock()
        self._timer: Optional[threading.Timer] = None
        self._timer_lock = threading.Lock()

    # ------------------------------------------------------------ plumbing
    @property
    def db(self):
        return getattr(self.project_manager, "db_intelligence", None)

    @property
    def collection(self):
        return getattr(self.llm_manager, "entity_collection", None)

    def available(self) -> bool:
        return bool(self.llm_manager and getattr(self.llm_manager, "ai_enabled", False)
                    and self.collection is not None and self.db is not None)

    def register_item_source(self, name: str, source: Callable[[Any], Dict[str, Item]]) -> None:
        """``source(db) -> {id: (text, metadata)}``; its items are indexed beside the entities."""
        self._item_sources[name] = source

    def model_name(self) -> str:
        if self.model_role_service:
            try:
                return self.model_role_service.resolve_role(ModelRole.EMBEDDING.value) or ""
            except Exception:
                pass
        name = getattr(self.llm_manager, "_embedding_model_name", None)
        return (name() if callable(name) else "") or getattr(self.llm_manager, "embedding_model", "") or ""

    # --------------------------------------------------------------- items
    def current_items(self, cancel_check=None) -> Dict[str, Item]:
        db, items = self.db, {}
        query = ArtifactQuery(artifact_types=["entity"], statuses=["complete"],
                              review_states=_LIVE_REVIEW, current_only=True)
        for row in db.iter_artifacts(query):
            if cancel_check and cancel_check():
                return {}
            meta = row.get("metadata") or {}
            if row.get("source_id") or int(meta.get("mention_count") or 0) <= 0:
                continue          # canonical, project-level entities that still have mentions
            items[row["artifact_id"]] = (entity_text(row), {"kind": "entity",
                                         "entity_type": str(meta.get("entity_type") or "UNKNOWN"),
                                         "label": str(row.get("exact_text") or "")})
        for source in list(self._item_sources.values()):
            items.update(source(db) or {})
        return items

    def _hash(self, model: str, identity: str, item: Item) -> str:
        text, meta = item
        return embedding_input_hash(model, {"artifact_id": identity, "exact_text": text,
                                            "metadata": {"entity_type": meta.get("entity_type"), "kind": meta.get("kind")}})

    # ---------------------------------------------------------------- sync
    def sync(self, cancel_check=None) -> Dict[str, int]:
        """Make the entity index match the current entities. Safe to run at any time."""
        if not self.available():
            return {"embedded": 0, "deleted": 0, "unchanged": 0, "skipped": 1}
        with self._sync_lock:
            return self._sync(cancel_check)

    def _sync(self, cancel_check) -> Dict[str, int]:
        db, collection, model = self.db, self.collection, self.model_name()
        items = self.current_items(cancel_check)
        ledger = {row["artifact_id"]: row for row in db.list_artifact_embeddings(PROJECT_SCOPE)
                  if row.get("embedding_ref_type") == REF_TYPE}
        hashes = {identity: self._hash(model, identity, item) for identity, item in items.items()}
        pending = [i for i in items if not (ledger.get(i, {}).get("status") == "complete"
                   and same_model(ledger[i].get("model_name"), model)
                   and ledger[i].get("input_hash") in (hashes[i], self._hash(ledger[i]["model_name"], i, items[i])))]
        if self._vectors_missing(collection, ledger, items):
            pending = list(items)
        embedded = 0
        for start in range(0, len(pending), BATCH):
            if cancel_check and cancel_check():
                break
            embedded += self._embed(pending[start:start + BATCH], items, hashes, model)
        gone = [identity for identity in ledger if identity not in items]
        if gone and not (cancel_check and cancel_check()):
            try:
                collection.delete(ids=gone)
            except Exception:
                pass
            db.delete_artifact_embeddings(gone)
        return {"embedded": embedded, "deleted": len(gone), "unchanged": len(items) - len(pending), "skipped": 0}

    @staticmethod
    def _vectors_missing(collection, ledger, items) -> bool:
        """A wiped or rebuilt collection holds fewer vectors than the ledger: embed everything again."""
        try:
            return collection.count() < sum(1 for identity in ledger if identity in items)
        except Exception:
            return False

    def _embed(self, ids: List[str], items, hashes, model) -> int:
        profile = profile_for(model)
        texts = [items[identity][0] for identity in ids]
        vectors = self.llm_manager.get_batch_embeddings([profile.document(text) for text in texts])
        dimension = validate_vectors(vectors, len(ids))
        metadata = [{**{k: v for k, v in items[i][1].items() if isinstance(v, (str, int, float, bool))},
                     "artifact_id": i, "model_name": model, "embedding_dimension": dimension} for i in ids]
        self.collection.upsert(ids=ids, embeddings=vectors, documents=texts, metadatas=metadata)
        for identity in ids:
            self.db.upsert_artifact_embedding(identity, {
                "source_id": PROJECT_SCOPE, "embedding_ref_type": REF_TYPE, "embedding_ref_id": identity,
                "status": "complete", "model_role": ModelRole.EMBEDDING.value, "model_name": model,
                "input_hash": hashes[identity]})
        return len(ids)

    # ------------------------------------------------------ debounced sync
    def watch(self, scheduler: Any = None, bus: Any = None) -> None:
        """Re-sync after entity stages finish and after review decisions (merges, renames, undo)."""
        if scheduler is not None and hasattr(scheduler, "add_stage_listener"):
            scheduler.add_stage_listener(self._stage_finished)
        signal = getattr(bus, "intelligence_state_changed", None)
        if signal is not None:
            signal.connect(self._intelligence_changed)
        for name in ("project_clearing_started",):
            closing = getattr(bus, name, None)
            if closing is not None:
                closing.connect(self._project_closing)

    def _stage_finished(self, _source_id, stage, status) -> None:
        if stage in SYNC_AFTER_STAGES and status == "complete":
            self.request_sync()

    def _intelligence_changed(self, event, _payload=None) -> None:
        if getattr(event, "value", event) in SYNC_AFTER_EVENTS:
            self.request_sync()

    def _project_closing(self, *_args) -> None:
        self.shutdown()

    def request_sync(self) -> None:
        """Re-sync shortly, off the calling thread; bursts of decisions coalesce into one run."""
        if not self.available():
            return
        project = (id(self.db), getattr(self.project_manager, "project_filepath", None))
        with self._timer_lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(SYNC_DELAY_S, self._timed_sync, args=(project,))
            self._timer.daemon = True
            self._timer.start()

    def _timed_sync(self, project) -> None:
        current = (id(self.db), getattr(self.project_manager, "project_filepath", None))
        if current != project:
            return                     # the project changed while waiting
        try:
            self.sync(cancel_check=lambda: (id(self.db), getattr(self.project_manager, "project_filepath", None)) != project)
        except Exception as exc:       # a background re-sync must never take the app down
            print(f"[EntityIndexService] re-sync failed: {exc}")

    def shutdown(self) -> None:
        with self._timer_lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    # --------------------------------------------------------------- query
    def search(self, text: str, *, top_k: int = 25, threshold: float = 0.0,
               entity_types: Iterable[str] = (), kinds: Iterable[str] = ()) -> List[Dict[str, Any]]:
        """Entities (and indexed concepts) whose names are similar in meaning to ``text``."""
        if not self.available() or not str(text or "").strip():
            return []
        vector = query_embedding(self.llm_manager, text)
        return self._nearest(vector, top_k, threshold, entity_types, kinds)

    def similar_to(self, entity_id: str, *, top_k: int = 15, threshold: float = 0.0,
                   entity_types: Iterable[str] = ()) -> List[Dict[str, Any]]:
        """Nearest names to an indexed entity's own vector (itself excluded)."""
        if not self.available():
            return []
        vector = stored_vector(self.collection, entity_id)
        if vector is None:
            return []
        rows = self._nearest(vector, top_k + 1, threshold, entity_types, ("entity",))
        return [row for row in rows if row["artifact_id"] != entity_id][:top_k]

    def has_vectors(self) -> bool:
        try:
            return self.available() and self.collection.count() > 0
        except Exception:
            return False

    def _nearest(self, vector, top_k, threshold, entity_types, kinds) -> List[Dict[str, Any]]:
        clauses = []
        if list(entity_types):
            clauses.append({"entity_type": {"$in": list(entity_types)}})
        if list(kinds):
            clauses.append({"kind": {"$in": list(kinds)}})
        where = clauses[0] if len(clauses) == 1 else ({"$and": clauses} if clauses else None)
        try:
            count = self.collection.count()
            if not count:
                return []
            raw = self.collection.query(query_embeddings=[list(vector)], n_results=min(int(top_k), count),
                                        where=where, include=["metadatas", "distances"])
        except Exception:
            return []
        ids = (raw.get("ids") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        distances = (raw.get("distances") or [[]])[0]
        found = [{"artifact_id": str(identity), "similarity": round(1.0 - float(distance), 4),
                  **(meta if isinstance(meta, dict) else {})}
                 for identity, meta, distance in zip(ids, metas, distances)]
        return self._current_only([row for row in found if row["similarity"] >= threshold])

    def _current_only(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Drop entities that changed since they were indexed (merged away, retired, rejected)."""
        entity_ids = [row["artifact_id"] for row in rows if row.get("kind") == "entity"]
        live = {row["artifact_id"] for row in self.db.list_artifacts_by_ids(entity_ids)
                if row.get("status") == "complete" and row.get("review_state") in _LIVE_REVIEW}
        concepts = set()
        if any(row.get("kind") != "entity" for row in rows):
            for source in list(self._item_sources.values()):
                concepts.update((source(self.db) or {}).keys())
        return [row for row in rows if row["artifact_id"] in live or row["artifact_id"] in concepts]
