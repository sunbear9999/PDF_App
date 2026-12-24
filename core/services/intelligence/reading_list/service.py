"""Reading list: matches per concept, suggested reading ranges, recommended sources.

Deterministic and read-only over the project: no model generates anything. The
embedding model is used only to compare meanings (entity names, passages, titles)
when it is installed; without it, entity terms still match by name and spelling.

All methods touch the project database: call them off the Qt thread
(``ArtifactTaskRunner(service_name="reading_list_service")``). ``build`` checks
``cancel_check`` between terms and sources. Results are ephemeral until
``save_list`` stores them in project metadata.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

from core.db.intelligence_artifact_queries import revision_token
from core.services.intelligence import similarity_defaults as defaults
from core.services.intelligence.reading_list import explanations, saved_lists
from core.services.intelligence.reading_list.known_works import KnownWorks
from core.services.intelligence.reading_list.models import (
    SCOPE_ENTITIES, SCOPE_GENERAL, ConceptTerm, Hit, ReadingListRequest)
from core.services.intelligence.reading_list.recommendations import Recommender
from core.services.intelligence.reading_list.term_matching import MatchEnv, match_term
from core.services.intelligence.reading_list.units import UnitResolver
from core.services.intelligence.reading_list.windows import rank_ranges
from core.services.intelligence.vector_similarity import cosine_for_ids, query_embedding

MAX_TITLE_CANDIDATES = 100


class ReadingListCancelled(Exception):
    pass


class ReadingListService:
    manages_project_locks = True          # reads lock per statement; saves take the project lock
    cancellable_operations = ("build",)

    def __init__(self, project_manager: Any = None, artifact_service: Any = None, entity_index_service: Any = None,
                 llm_manager: Any = None, research_focus_service: Any = None, known_work_registry: Any = None) -> None:
        self.project_manager, self.artifact_service = project_manager, artifact_service
        self.entity_index_service, self.llm_manager = entity_index_service, llm_manager
        self.research_focus_service, self.known_work_registry = research_focus_service, known_work_registry

    @property
    def db(self):
        return getattr(self.project_manager, "db_intelligence", None)

    # ----------------------------------------------------------------- build
    def build(self, request: Any, cancel_check: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
        db = self._require_db()
        request = (request if isinstance(request, ReadingListRequest) else ReadingListRequest.from_dict(request)).validated()
        cancel = cancel_check or (lambda: False)
        started = time.perf_counter()
        sources = {s["id"]: s for s in self.project_manager.list_sources() or []}
        allowed = self._allowed_sources(db, request, sources)
        env = MatchEnv(db=db, resolver=UnitResolver(db, sources), allowed_sources=allowed, regions=set(request.regions),
                       entity_index=self.entity_index_service, llm=self.llm_manager, cancel=cancel)
        passage_types = getattr(self.artifact_service, "reading_list_passage_types", None)
        if callable(passage_types):
            env.extra_word_types = tuple(passage_types())
        matches, hits = [], []
        for index in range(len(request.terms)):
            self._check(cancel)
            found = match_term(env, request, index)
            hits.extend(found["hits"])
            matches.append(self._match_summary(request, index, found))
        self._check(cancel)
        ranges = rank_ranges(hits, max_span=request.max_span, min_unique_terms=request.min_unique_terms,
                             limit=request.max_ranges, snap_to_section=request.snap_to_section, cancel=cancel)
        self._check(cancel)
        self._describe_ranges(ranges, request, env.resolver, sources)
        recommendations = self._recommend(db, request, hits, matches, ranges, sources, allowed, cancel)
        shown = {h["source_id"] for m in matches for h in m["hits"]} | {r["source_id"] for r in ranges} | {
            c["source_id"] for rec in recommendations for c in rec.get("context") or []}
        return {"request": request.to_dict(), "matches": matches, "ranges": ranges, "sources": recommendations,
                "source_titles": {sid: _title(sources.get(sid)) for sid in sorted(shown) if sid},
                "revision_token": revision_token(db), "model": self._model_name(),
                "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "seconds": round(time.perf_counter() - started, 3), "notes": list(env.notes),
                "scope": {"sources": len(allowed) if allowed is not None else len(sources)}}

    def _allowed_sources(self, db, request: ReadingListRequest, sources) -> Optional[Set[str]]:
        if not request.source_ids and not request.source_tags:
            return None
        allowed = set(request.source_ids) & set(sources) if request.source_ids else set(sources)
        if request.source_tags:
            marks = ",".join("?" for _ in request.source_tags)
            try:
                paths = {row[0] for row in db._conn.execute(
                    f"SELECT dt.doc_id FROM doc_tags dt JOIN tags t ON t.id=dt.tag_id WHERE t.name IN ({marks})",
                    request.source_tags).fetchall()}
            except sqlite3.Error:
                paths = set()
            allowed = {identity for identity in allowed if sources[identity].get("path") in paths}
        return allowed

    def _match_summary(self, request: ReadingListRequest, index: int, found: Dict[str, Any]) -> Dict[str, Any]:
        term = request.terms[index]
        ordered = sorted(found["hits"], key=lambda h: (-h.score, h.source_id, h.unit if h.unit is not None else 1 << 30))
        return {"term": term.text, "scope": term.scope, "threshold": request.term_threshold(index),
                "unavailable": found["unavailable"], "total": len(found["hits"]),
                "entities": [{**e, "info": explanations.explain_entity(e, term)} for e in found["entities"]],
                "hits": [h.to_dict() for h in ordered[:request.max_matches]]}

    def _describe_ranges(self, ranges, request, resolver: UnitResolver, sources) -> None:
        for window in ranges:
            source_id, kind = window["source_id"], window["unit_kind"]
            span_text = resolver.span_label(source_id, window["start"], window["end"], kind)
            place = (lambda unit, s=source_id, k=kind: resolver.label(s, unit, k) if unit is not None else "an unplaced spot")
            window.update(source_title=_title(sources.get(source_id)), place=span_text,
                          coverage=f"{len(window['terms'])}/{len(request.terms)}",
                          info=explanations.explain_range(window, request.terms, place, span_text))

    def _recommend(self, db, request, hits: List[Hit], matches, ranges, sources, allowed, cancel):
        recommender = Recommender(self.artifact_service, db, cancel)
        term_names = {}
        for index, (term, match) in enumerate(zip(request.terms, matches)):
            names = {term.text}
            for entity in match["entities"]:
                names.add(entity.get("name") or "")
            term_names[index] = {n for n in names if len(n) >= 3}
        recommender.collect(sorted(allowed) if allowed is not None else sorted(sources), hits, term_names,
                            self._title_scores(request, allowed))
        self._check(cancel)
        known = KnownWorks(db._conn, list(sources.values()), self.known_work_registry)
        rows = recommender.ranked(ranges=ranges, min_citing=request.min_citing_passages, year_from=request.year_from,
                                  year_to=request.year_to, known=known, hide_known=request.hide_known,
                                  limit=request.max_sources)
        name = lambda source_id: _title(sources.get(source_id))
        for row in rows:
            row["info"] = explanations.explain_source(row, request.terms, name)
        return rows

    def _title_scores(self, request: ReadingListRequest, allowed) -> Dict[str, Dict[int, float]]:
        """Bibliography titles close in meaning to each term (titles are embedded by the Embeddings stage)."""
        llm = self.llm_manager
        collection = getattr(llm, "collection", None)
        scores: Dict[str, Dict[int, float]] = {}
        if llm is None or not getattr(llm, "ai_enabled", False) or collection is None:
            return scores
        for index, term in enumerate(request.terms):
            threshold = request.term_threshold(index) if term.scope == SCOPE_GENERAL else max(
                defaults.TITLE, request.term_threshold(index))
            try:
                vector = query_embedding(llm, term.text)
                clauses = [{"artifact_type": "citation_entry"}]
                if allowed is not None:
                    clauses.append({"source_id": {"$in": sorted(allowed)}})
                raw = collection.query(query_embeddings=[list(vector)], n_results=MAX_TITLE_CANDIDATES,
                                       where=clauses[0] if len(clauses) == 1 else {"$and": clauses}, include=["metadatas"])
            except Exception:
                continue
            ids = [str(i) for i in (raw.get("ids") or [[]])[0]]
            for identity, score in cosine_for_ids(collection, vector, ids).items():
                if score >= threshold:
                    scores.setdefault(identity, {})[index] = score
        return scores

    # -------------------------------------------------------- focuses, saves
    def focus_terms(self) -> List[Dict[str, Any]]:
        """Research focuses as concept rows: entities match registered entities, concepts match any passage."""
        service = self.research_focus_service
        if service is None:
            return []
        rows = []
        for focus in service.list_focuses():
            if focus.get("missing"):
                continue
            scope = SCOPE_ENTITIES if focus["kind"] == "entity" else SCOPE_GENERAL
            rows.append({"text": focus.get("label") or focus.get("key"), "scope": scope, "threshold": focus.get("threshold")})
        return rows

    def list_saved(self) -> Dict[str, Any]:
        self._require_db()
        return saved_lists.summaries(self.project_manager)

    def open_saved(self, list_id: str) -> Dict[str, Any]:
        db = self._require_db()
        item = saved_lists.get(self.project_manager, list_id)
        return {**item, "stale": item.get("revision_token") != revision_token(db),
                "model_changed": bool(item.get("model")) and item.get("model") != self._model_name()}

    def save_list(self, name: str, request: Dict[str, Any], result: Dict[str, Any], expected_token: str = "",
                  list_id: str = "") -> Dict[str, Any]:
        self._require_db()
        with self.project_manager.db_lock:
            return saved_lists.save(self.project_manager, name=name, request=request, result=result,
                                    expected_token=expected_token, list_id=list_id)

    def delete_saved(self, list_id: str, expected_token: str = "") -> Dict[str, Any]:
        self._require_db()
        with self.project_manager.db_lock:
            return saved_lists.delete(self.project_manager, list_id, expected_token)

    # -------------------------------------------------------------- plumbing
    def _require_db(self):
        db = self.db
        if db is None or not db._conn:
            raise ValueError("Open a project first.")
        return db

    @staticmethod
    def _check(cancel) -> None:
        if cancel():
            raise ReadingListCancelled("Reading list cancelled.")

    def _model_name(self) -> str:
        index = self.entity_index_service
        return index.model_name() if index is not None and hasattr(index, "model_name") else ""


def _title(source: Optional[Dict[str, Any]]) -> str:
    source = source or {}
    path = str(source.get("path") or "").replace("\\", "/")
    return source.get("title") or path.rsplit("/", 1)[-1] or source.get("id") or ""


def terms_from(rows: List[Dict[str, Any]]) -> List[ConceptTerm]:
    return [ConceptTerm(**{k: v for k, v in row.items() if k in ("text", "scope", "threshold")}) for row in rows]
