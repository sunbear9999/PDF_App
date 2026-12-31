"""Find the evidence for each concept term.

* **Entities scope** (default): the term is matched against registered entities —
  exactly (name or alias, score 1.00), then by meaning through the entity-name
  index (cosine at or above the entity threshold), or, without an embedding model,
  by similar wording (rapidfuzz ≥ 90). Every current mention of a matched entity
  inside the scope becomes a hit.
* **General scope**: passages that use the term's words (keyword index, no
  model needed; the last word may take a short ending: "disease" finds
  "diseases"), plus passages whose stored vector is close to the term (true
  cosine, at or above the term's threshold). Only vectors made from the
  passage's current text with the model's task prefixes are scored. Sources
  that are unindexed, partly indexed or indexed by an older Embeddings version
  are reported by the app-wide ``index_coverage`` toast, not here.

Hits outside the selected sources or regions are dropped here, so later stages
never see them.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from core.services.intelligence import similarity_defaults as defaults
from core.services.intelligence import index_coverage
from core.services.intelligence.embedding_identity import VECTOR_CURRENT, vector_state
from core.services.intelligence.reading_list.models import (
    KIND_CHUNK, KIND_ENTITY, SCOPE_GENERAL, ConceptTerm, Hit, ReadingListRequest)
from core.services.intelligence.reading_list.units import UnitResolver, region_of
from core.services.intelligence.vector_similarity import cosine_for_ids, query_embedding

MAX_ENTITIES_PER_TERM = 8
MAX_PASSAGE_CANDIDATES = 300
MAX_WORD_HITS = 3000             # literal matches per term; more is reported, not silently dropped
MIN_ENDING_WORD = 4              # "gold" → "golden"; "ai" must match exactly ("aid" is another word)
MAX_ENDING = 3
# Blocks count only when none of their own sentences matched (sentencing can skip or split a block).
WORD_TYPES = ("sentence", "transcript_segment", "table_row", "block")
FUZZY_CUTOFF = 90
FUZZY_POOL = 5000
PASSAGE_TYPES = ["sentence", "block", "transcript_segment", "table_row", "argument_unit", "summary"]
_LIVE = {"unreviewed", "verified", "corrected"}
_TEXT_CHARS = 240


@dataclass
class MatchEnv:
    db: Any
    resolver: UnitResolver
    allowed_sources: Optional[Set[str]]          # None = every source
    regions: Set[str]
    entity_index: Any = None
    llm: Any = None
    cancel: Callable[[], bool] = lambda: False
    notes: List[str] = field(default_factory=list)
    extra_word_types: tuple = ()


def match_term(env: MatchEnv, request: ReadingListRequest, index: int) -> Dict[str, Any]:
    """Hits and a summary for one term: ``{"term", "entities", "hits", "unavailable"}``."""
    term: ConceptTerm = request.terms[index]
    threshold = request.term_threshold(index)
    if term.scope == SCOPE_GENERAL:
        hits, unavailable = _general(env, term.text, index, threshold)
        return {"term": term, "entities": [], "hits": hits, "unavailable": unavailable}
    entities, unavailable = _entities(env, term.text, defaults.entity_threshold(threshold))
    hits: List[Hit] = []
    for entity in entities:
        if env.cancel():
            break
        hits.extend(_mentions(env, entity, index))
        entity["mentions_in_scope"] = sum(1 for hit in hits if hit.entity_id == entity["entity_id"])
    if not entities and not unavailable:
        unavailable = (f"No entity is named “{term.text}”. Tick General to find passages that use or mean it, "
                       "or ★ it as a research focus to make it an entity.")
    return {"term": term, "entities": entities, "hits": hits, "unavailable": unavailable}


# ------------------------------------------------------------------ entities
def _entities(env: MatchEnv, text: str, threshold: float):
    found: Dict[str, Dict[str, Any]] = {}
    for row in _exact(env.db, text):
        found[row["entity_id"]] = row
    index, near = env.entity_index, None
    unavailable = "No entity-name vectors yet: matched by spelling only."
    if index is not None and index.has_vectors():
        try:
            near = index.search(text, top_k=MAX_ENTITIES_PER_TERM * 2, threshold=threshold, kinds=("entity",))
            unavailable = ""
        except Exception as error:      # stored vectors are there, but no model to embed the question with
            index_coverage.search_failed(error)
            unavailable = "The embedding model did not answer: matched by spelling only."
    for row in near or []:
        found.setdefault(row["artifact_id"], {"entity_id": row["artifact_id"], "score": float(row["similarity"]),
                                              "via": "meaning", "threshold": threshold})
    if near is None:
        for row in _fuzzy(env.db, text):
            found.setdefault(row["entity_id"], {**row, "threshold": FUZZY_CUTOFF / 100})
    rows = sorted(found.values(), key=lambda r: -r["score"])[:MAX_ENTITIES_PER_TERM]
    names = {r["artifact_id"]: r for r in env.db.list_artifacts_by_ids([r["entity_id"] for r in rows])}
    result = []
    for row in rows:
        entity = names.get(row["entity_id"])
        if not entity or entity.get("status") != "complete" or entity.get("review_state") not in _LIVE:
            continue
        meta = entity.get("metadata") or {}
        result.append({**row, "threshold": row.get("threshold", 1.0), "name": entity.get("exact_text") or "",
                       "entity_type": meta.get("entity_type") or "", "mentions": int(meta.get("mention_count") or 0)})
    return result, unavailable


def _exact(db, text: str) -> List[Dict[str, Any]]:
    folded = text.casefold()
    rows = db._conn.execute(
        "SELECT a.artifact_id, a.exact_text, a.metadata_json FROM intelligence_artifacts a "
        "WHERE a.artifact_type='entity' AND a.source_id IS NULL AND a.status='complete' "
        "AND (lower(a.exact_text)=lower(?) OR EXISTS (SELECT 1 FROM json_each(a.metadata_json, '$.aliases') j "
        "WHERE lower(j.value)=lower(?)))", (text, text)).fetchall()
    result = []
    for identity, name, _meta in rows:
        via = "exact name" if str(name or "").casefold() == folded else "alias"
        result.append({"entity_id": identity, "score": 1.0, "via": via, "threshold": 1.0})
    return result


def _fuzzy(db, text: str) -> List[Dict[str, Any]]:
    try:
        from rapidfuzz import fuzz, process
    except ImportError:
        return []
    rows = db._conn.execute(
        "SELECT artifact_id, exact_text FROM intelligence_artifacts WHERE artifact_type='entity' AND source_id IS NULL "
        "AND status='complete' ORDER BY CAST(json_extract(metadata_json, '$.mention_count') AS INTEGER) DESC LIMIT ?",
        (FUZZY_POOL,)).fetchall()
    names = {identity: str(name or "") for identity, name in rows}
    best = process.extract(text, names, scorer=fuzz.WRatio, score_cutoff=FUZZY_CUTOFF, limit=MAX_ENTITIES_PER_TERM)
    return [{"entity_id": key, "score": round(score / 100, 4), "via": "similar wording"} for _name, score, key in best]


def _mentions(env: MatchEnv, entity: Dict[str, Any], index: int) -> List[Hit]:
    hits = []
    for row in env.db.list_entity_mentions_for_canonical(entity["entity_id"]):
        source_id = row.get("source_id") or ""
        region = region_of(row)
        if (env.allowed_sources is not None and source_id not in env.allowed_sources) or region not in env.regions:
            continue
        unit, kind = env.resolver.locate(row)
        hits.append(Hit(term=index, kind=KIND_ENTITY, artifact_id=row["artifact_id"], source_id=source_id,
                        unit=unit, unit_kind=kind, score=float(entity["score"]), threshold=float(entity["threshold"]),
                        via=entity["via"], region=region, block=str((row.get("locator") or {}).get("block_id") or ""),
                        section=" > ".join(map(str, row.get("section_path") or [])),
                        text=str(row.get("exact_text") or "")[:_TEXT_CHARS], entity_id=entity["entity_id"],
                        entity_name=entity.get("name") or ""))
    return hits


# ------------------------------------------------------------------ passages
def _general(env: MatchEnv, text: str, index: int, threshold: float):
    """Literal word matches first (score 1.00), then meaning matches not already found."""
    found = {hit.artifact_id: hit for hit in _word_hits(env, text, index)}
    meaning, note = _passages(env, text, index, threshold)
    for hit in meaning:
        found.setdefault(hit.artifact_id, hit)
    return list(found.values()), note


def word_pattern(text: str):
    """Whole-word, case-insensitive; a last word of 4+ letters may take up to 3 more letters."""
    words = [re.escape(word) for word in str(text or "").split()]
    if not words:
        return None
    ending = r"\w{0,%d}" % MAX_ENDING if len(words[-1]) >= MIN_ENDING_WORD else ""
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + ending + r"(?!\w)", re.IGNORECASE)


def _word_hits(env: MatchEnv, text: str, index: int) -> List[Hit]:
    pattern = word_pattern(text)
    phrase = " ".join(str(text or "").replace('"', " ").split())
    if pattern is None or not phrase:
        return []
    matched, blocks = [], []
    ids = _word_candidates(env, phrase)
    for start in range(0, len(ids), 100):
        if env.cancel() or len(matched) >= MAX_WORD_HITS:
            break
        for row in env.db.list_artifacts_by_ids(ids[start:start + 100]):
            if row.get("review_state") in {"rejected", "superseded"} or not pattern.search(row.get("exact_text") or ""):
                continue
            (blocks if row.get("artifact_type") == "block" else matched).append(row)
    covered = {row.get("parent_artifact_id") for row in matched}
    matched += [row for row in blocks if row["artifact_id"] not in covered]
    hits = [hit for hit in (_hit(env, row, index, 1.0, 1.0, "uses the words") for row in matched) if hit is not None]
    if len(hits) >= MAX_WORD_HITS:
        env.notes.append(f"“{text}”: only the first {MAX_WORD_HITS:,} passages that use the words were used.")
    return hits[:MAX_WORD_HITS]


def _word_candidates(env: MatchEnv, phrase: str) -> List[str]:
    """Ids of passages whose text may contain the phrase (checked exactly by the caller)."""
    prefix = "*" if len(phrase.split()[-1]) >= MIN_ENDING_WORD else ""
    word_types = tuple(dict.fromkeys((*WORD_TYPES, *env.extra_word_types)))
    types = ",".join("?" for _ in word_types)
    scope, scope_params = "", []
    if env.allowed_sources is not None:
        scope = f" AND a.source_id IN ({','.join('?' for _ in env.allowed_sources)})"
        scope_params = sorted(env.allowed_sources)
    tail = f"AND a.artifact_type IN ({types}) AND a.status='complete'{scope} ORDER BY a.source_id, a.artifact_id"
    try:
        rows = env.db._conn.execute(
            "SELECT a.artifact_id FROM intelligence_artifacts_fts f JOIN intelligence_artifacts a "
            f"ON a.artifact_id=f.artifact_id WHERE intelligence_artifacts_fts MATCH ? {tail}",
            (f'exact_text : "{phrase}"{prefix}', *word_types, *scope_params)).fetchall()
    except sqlite3.OperationalError:          # SQLite without FTS5: scan by LIKE
        rows = env.db._conn.execute(
            f"SELECT a.artifact_id FROM intelligence_artifacts a WHERE a.exact_text LIKE ? {tail}",
            (f"%{phrase}%", *word_types, *scope_params)).fetchall()
    return list(dict.fromkeys(row[0] for row in rows))


def _passages(env: MatchEnv, text: str, index: int, threshold: float):
    llm = env.llm
    collection = getattr(llm, "collection", None)
    index_coverage.note_search(sorted(env.allowed_sources) if env.allowed_sources is not None else None)
    if llm is None or not getattr(llm, "ai_enabled", False) or collection is None:
        return [], "Meaning matches need the embedding model (AI Setup); matched by the words only."
    try:
        count = collection.count()
        vector = query_embedding(llm, text)
        clauses = [{"artifact_type": {"$in": PASSAGE_TYPES}}]
        if env.allowed_sources is not None:
            clauses.append({"source_id": {"$in": sorted(env.allowed_sources)}})
        raw = collection.query(query_embeddings=[list(vector)], n_results=max(1, min(MAX_PASSAGE_CANDIDATES, count)),
                               where=clauses[0] if len(clauses) == 1 else {"$and": clauses}, include=["metadatas"])
    except Exception as error:
        index_coverage.search_failed(error)
        return [], f"Passage search failed: {error}"
    ids = [str(identity) for identity in (raw.get("ids") or [[]])[0]]
    scores = cosine_for_ids(collection, vector, ids)     # thresholded after the vector-state check
    return _passage_hits(env, scores, index, threshold), ""


def _passage_hits(env: MatchEnv, scores: Dict[str, float], index: int, threshold: float) -> List[Hit]:
    hits = []
    identities = sorted(scores, key=lambda i: -scores[i])
    for start in range(0, len(identities), 100):
        for row in env.db.list_artifacts_by_ids(identities[start:start + 100]):
            state = _vector_state(env.db, row)
            if state != VECTOR_CURRENT or scores[row["artifact_id"]] < threshold:
                continue
            hit = _hit(env, row, index, round(scores[row["artifact_id"]], 4), threshold, "passage")
            if hit is not None:
                hits.append(hit)
    return hits


def _hit(env: MatchEnv, row: Dict[str, Any], index: int, score: float, threshold: float, via: str) -> Optional[Hit]:
    region = region_of(row)
    source_id = row.get("source_id") or ""
    if region not in env.regions or (env.allowed_sources is not None and source_id not in env.allowed_sources):
        return None
    unit, kind = env.resolver.locate(row)
    return Hit(term=index, kind=KIND_CHUNK, artifact_id=row["artifact_id"], source_id=source_id, unit=unit,
               unit_kind=kind, score=score, threshold=threshold, via=via, region=region,
               block=str((row.get("locator") or {}).get("block_id") or ""),
               section=" > ".join(map(str, row.get("section_path") or [])),
               text=str(row.get("exact_text") or "")[:_TEXT_CHARS])


def _vector_state(db, row: Dict[str, Any]) -> str:
    """``current`` only for a live passage whose vector was made from its current text with task prefixes."""
    if row.get("status") != "complete" or row.get("review_state") in {"rejected", "superseded"}:
        return "stale"
    return vector_state(db.get_artifact_embedding(row["artifact_id"]), row)
