"""Find evidence: candidate passages that may answer a question or bear on a claim.

A plain retrieval pass over the project index, run with a workspace card's text as
the query: the shared ``HybridRetrievalService`` fuses its keyword, entity and
embedding signals, then reranks the head with the small ONNX cross-encoder when it
is installed (AI Setup), else with its deterministic lexical rerank. Nothing is
generated and nothing is judged: the results are candidates for the user to read,
and each one keeps the artifact id needed to jump to its exact place in the source.

Runs off the Qt thread through ``ArtifactTaskRunner`` (operation ``find``).
"""
from __future__ import annotations

import unicodedata
from dataclasses import replace
from typing import Any, Dict, Iterable, List, Optional

# Passage-level artifacts only: entities, relations and citations are not quotes.
PASSAGE_TYPES = ["sentence", "argument_unit", "transcript_segment", "block", "annotation", "table"]
MIN_CHARS = 25          # shorter rows are headings and fragments, not quotable evidence
MAX_QUERY_CHARS = 1000
DEFAULT_LIMIT = 12
POOL_FACTOR = 3         # retrieve and rerank this many times the shown count, then filter


def _fold(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _letters(text: str) -> str:
    """Letters and digits only: bullets, zero-width spaces, hyphenation and joined letters (ﬁ) do not make a new passage."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", str(text or "")).lower() if ch.isalnum())


def _drop_overlaps(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep the best-ranked of passages that are the same text or contain one another
    (one sentence is often also stored inside its block and as an argument unit)."""
    kept, keys = [], []
    for item in items:
        key = _letters(item.get("text"))
        if key and any(key in other or other in key for other in keys):
            continue
        kept.append(item)
        keys.append(key)
    return kept


def _by_meaning(row) -> bool:
    return "embedding" in (getattr(row, "score_breakdown", None) or {})


def _matched_text(row) -> str:
    """The item's text; of a very long one only the part that matched."""
    text = str(getattr(row, "exact_text", "") or "")
    first, last = (getattr(row, "metadata", None) or {}).get("matched_range") or (0, len(text))
    return text[first:last] if 0 <= first < last <= len(text) else text


class EvidenceCandidateService:
    """Holds the retrieval service; ``find`` is the runner operation."""

    # Embedding and reranking take a second or two; each statement locks the shared connection itself.
    manages_project_locks = True

    def __init__(self, retrieval, project_manager=None):
        self.retrieval = retrieval
        self.project_manager = project_manager or getattr(retrieval, "project_manager", None)

    @property
    def db(self):
        return getattr(self.retrieval, "db", None)

    def reranker_available(self) -> bool:
        encoder = getattr(self.retrieval, "cross_encoder", None)
        try:
            return bool(encoder is not None and encoder.is_available())
        except Exception:
            return False

    def find(self, query: str, *, board_artifact_ids: Iterable[str] = (), on_board_texts: Iterable[str] = (),
             limit: int = DEFAULT_LIMIT, allowed_docs: Optional[List[str]] = None, meaning_first: bool = False,
             **_ignored) -> Dict[str, Any]:
        """``meaning_first`` ranks by meaning alone, and falls back to words when that finds nothing."""
        query = " ".join(str(query or "").split())[:MAX_QUERY_CHARS]
        limit = max(1, min(int(limit or DEFAULT_LIMIT), 50))
        result = {"query": query, "items": [], "searched": 0, "by_meaning": False,
                  "reranker": "cross-encoder" if self.reranker_available() else "lexical"}
        if len(query) < 3 or self.retrieval is None:
            return result
        pool = limit * POOL_FACTOR
        encoder = getattr(self.retrieval, "cross_encoder", None) if result["reranker"] == "cross-encoder" else None
        # With the cross-encoder we rerank the whole filtered pool here (the shared rerank adds raw
        # logits to only the head, so unscored tail rows could outrank it); without it, keep the
        # retrieval's own lexical rerank.
        plan = self.retrieval.build_plan(query, allowed_docs=allowed_docs, max_results=pool,
                                         artifact_types=list(PASSAGE_TYPES), graph_expansion=0,
                                         use_reranker=encoder is None)
        rows = []
        if meaning_first:
            rows = list(self.retrieval.retrieve(replace(plan, use_keyword=False, use_structured=False, use_reranker=False)) or [])
            rows = [row for row in rows if _by_meaning(row)]
        rows = rows or list(self.retrieval.retrieve(plan) or [])
        result["searched"] = len(rows)
        result["by_meaning"] = any(_by_meaning(row) for row in rows)
        items = self._candidates(rows, query, set(board_artifact_ids or ()),
                                 {_fold(t) for t in on_board_texts or () if t}, pool)
        if encoder is not None and items:
            scores = encoder.score(query, [item["text"] for item in items])
            if any(scores):
                for item, score in zip(items, scores):
                    item["rerank_score"] = round(float(score), 3)
                items.sort(key=lambda item: item["rerank_score"], reverse=True)
            else:
                result["reranker"] = "lexical"     # the model failed at run time: fusion order stands
        result["items"] = _drop_overlaps(items)[:limit]
        return result

    def _candidates(self, rows, query, board_ids, on_board, limit) -> List[Dict[str, Any]]:
        paths = self._source_paths()
        own, seen, items = _fold(query), set(), []
        for row in rows:
            text = " ".join(_matched_text(row).split())
            folded = _fold(text)
            if len(text) < MIN_CHARS or folded in seen or folded == own:
                continue
            seen.add(folded)
            locator = dict(getattr(row, "locator", None) or {})
            page = locator.get("page")
            breakdown = dict(getattr(row, "score_breakdown", None) or {})
            items.append({
                "artifact_id": row.artifact_id, "artifact_type": row.artifact_type,
                "source_id": row.source_id or "", "source_title": row.source_title or "",
                "source_path": paths.get(row.source_id or "", ""), "locator": locator,
                "page": page if isinstance(page, int) else None,
                "timestamp": locator.get("start") if isinstance(locator.get("start"), (int, float)) else None,
                "text": text, "score": round(float(row.score or 0.0), 4),
                "signals": sorted(breakdown), "reason": row.retrieval_reason or "",
                "on_board": folded in on_board or row.artifact_id in board_ids,
            })
            if len(items) >= limit:
                break
        return items

    def _source_paths(self) -> Dict[str, str]:
        pm = self.project_manager
        try:
            return {str(s.get("id")): s.get("path") or "" for s in (pm.list_sources() if pm else [])}
        except Exception:
            return {}
