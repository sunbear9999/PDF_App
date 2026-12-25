"""Find methods guidance in one profile's documents, and nowhere else.

Keyword search (FTS5) and meaning search (when the model and vectors exist) are fused by
rank. A passage must also be relevant in absolute terms, so a profile that says nothing on
a topic returns nothing instead of its least bad passage. The optional cross-encoder the
app already offers in AI Setup refines the order and drops passages it finds off-topic.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.services.methodology import intent
from core.services.methodology.library import READY, MethodologyLibrary
from core.services.methodology.vectors import PassageVectors

RRF_K = 60
POOL = 40
RERANK_POOL = 24
MIN_COVERAGE = 0.5            # share of the search's information a keyword hit must contain
MIN_COSINE_MARGIN = 0.13      # a meaning hit must exceed the library's average similarity by this much
MIN_COSINE_Z = 2.0            # ... and stand this many deviations above it
MIN_RERANK_SCORE = -3.0       # cross-encoder logit; measured: off-topic passages score below -3.5
PER_SECTION = 2
PRIORITY_STEP = 0.15
_TERM = re.compile(r"[^\W_]{3,}")


@dataclass
class Retrieval:
    passages: List[Dict[str, Any]] = field(default_factory=list)
    searches: List[str] = field(default_factory=list)
    unanswered: List[str] = field(default_factory=list)
    second_pass: List[str] = field(default_factory=list)
    mode: str = "keyword"                 # "hybrid" when meaning search took part
    note: str = ""


class MethodologyRetriever:
    def __init__(self, library: MethodologyLibrary, vectors: PassageVectors, reranker: Any = None) -> None:
        self.library, self.db, self.vectors, self.reranker = library, library.db, vectors, reranker

    def retrieve(self, profile: Dict[str, Any], plan: intent.ResearchPlan, limit: int,
                 cancelled: Callable[[], bool] = lambda: False) -> Retrieval:
        result = Retrieval(searches=list(plan.searches))
        scope = self._scope(profile)
        if not scope or not plan.searches:
            return result
        hits = self._run(plan.searches, scope, result, cancelled)
        result.unanswered = [s for s in plan.searches if not hits.get(s)]
        if result.unanswered and not cancelled():
            result.second_pass = intent.broader_searches(plan)
            for search, found in self._run(result.second_pass, scope, result, cancelled).items():
                hits.setdefault(search, found)
        result.passages = self._choose(hits, scope, limit)
        return result

    def search_library(self, text: str, source_ids: Optional[Sequence[str]] = None, limit: int = 30) -> List[Dict[str, Any]]:
        """Plain search for the library window; includes reference lists and other back matter."""
        sources = [s for s in self.library.sources() if s["status"] == READY and (not source_ids or s["id"] in source_ids)]
        rows = self.db.lexical(_match(_terms(text), " "), [s["current_version"] for s in sources], limit, body_only=False)
        found = self.db.passages([r["rowid"] for r in rows])
        by_version = {s["current_version"]: s for s in sources}
        return [{**found[r["rowid"]], "source": by_version[r["version_id"]]} for r in rows]

    # ----------------------------------------------------------- pieces
    def _scope(self, profile: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """version id → source, for the profile's enabled, ready documents only."""
        sources = {s["id"]: s for s in self.library.sources() if s["status"] == READY}
        return {sources[link["source_id"]]["current_version"]: {**sources[link["source_id"]], "priority": link["priority"]}
                for link in profile.get("sources", []) if link["enabled"] and link["source_id"] in sources}

    def _run(self, searches, scope, result, cancelled) -> Dict[str, List[Tuple[int, float]]]:
        versions = list(scope)
        meaning = self._meaning(searches, versions, result)
        found: Dict[str, List[Tuple[int, float]]] = {}
        for index, search in enumerate(searches):
            if cancelled():
                break
            scores: Dict[int, float] = {}
            for ranked in (self._keyword(search, versions), meaning[index] if index < len(meaning) else []):
                for rank, rowid in enumerate(ranked):
                    scores[rowid] = scores.get(rowid, 0.0) + 1.0 / (RRF_K + rank + 1)
            found[search] = self._refine(search, sorted(scores.items(), key=lambda item: -item[1]))
        return found

    def _keyword(self, search: str, versions: List[str]) -> List[int]:
        """Hits holding most of the search's information; a rare or unknown word counts for more."""
        terms = _terms(search)
        rows = self.db.lexical(_match(terms, " OR "), versions, POOL * 2)
        if not rows:
            return []
        total = max(1, sum(1 for _ in self._bodies(versions)))
        weights, members = {}, {}
        for term in terms:
            members[term] = {r["rowid"] for r in self.db.lexical(_match([term], ""), versions, total)}
            weights[term] = math.log(1 + total / (1 + len(members[term])))
        whole = sum(weights.values()) or 1.0
        needed = min(2, len(terms))
        kept = []
        for row in rows:
            matched = [t for t in terms if row["rowid"] in members[t]]
            if len(matched) >= needed and sum(weights[t] for t in matched) / whole >= MIN_COVERAGE:
                kept.append(row["rowid"])
        return kept[:POOL]

    def _bodies(self, versions: List[str]):
        marks = ",".join("?" * len(versions))
        return self.db.rows(f"SELECT rowid FROM passages WHERE role='body' AND version_id IN ({marks})", versions)

    def _meaning(self, searches, versions, result) -> List[List[int]]:
        try:
            ranked = self.vectors.search(searches, versions, 100_000)
        except Exception as exc:                    # model stopped or changed: keyword search still answers
            result.note = f"Meaning search was unavailable ({exc}); keyword search was used."
            return []
        if not ranked:
            result.note = result.note or "Keyword search only: meaning search has not been prepared for these documents."
            return []
        result.mode = "hybrid"
        return [self._relevant(items) for items in ranked]

    @staticmethod
    def _relevant(items: List[Tuple[int, float]]) -> List[int]:
        """Hits that stand out from the whole library, whatever scale the model's cosines use."""
        scores = [score for _rowid, score in items]
        mean = sum(scores) / len(scores)
        deviation = math.sqrt(sum((s - mean) ** 2 for s in scores) / len(scores))
        floor = mean + max(MIN_COSINE_MARGIN, MIN_COSINE_Z * deviation)
        return [rowid for rowid, score in items[:POOL] if score >= floor]

    def _refine(self, search: str, ranked: List[Tuple[int, float]]) -> List[Tuple[int, float]]:
        if self.reranker is None or not ranked:
            return ranked
        head = ranked[:RERANK_POOL]
        texts = self.db.passages([rowid for rowid, _score in head])
        try:
            order = self.reranker.rerank(search, [(texts[r]["text"], r) for r, _s in head], top_k=RERANK_POOL)
        except Exception as exc:
            print(f"[Methodology] Reranker skipped: {exc}")
            return ranked
        if not order:
            return ranked
        # Fuse the two orders: the reranker reads the passage, the first stage knows both signals.
        place = {rowid: i for i, (rowid, score) in enumerate(order) if score >= MIN_RERANK_SCORE}
        fused = [(rowid, 1.0 / (RRF_K + i + 1) + 2.0 / (RRF_K + place[rowid] + 1))
                 for i, (rowid, _s) in enumerate(head) if rowid in place]
        return sorted(fused, key=lambda item: -item[1])

    def _choose(self, hits, scope, limit) -> List[Dict[str, Any]]:
        """Best of each search in turn, so every part of the plan is covered; at most two per section."""
        passages = self.db.passages(list({rowid for ranked in hits.values() for rowid, _s in ranked[:RERANK_POOL]}))

        def weighted(ranked):
            return sorted(((r, s * (1 + PRIORITY_STEP * scope[passages[r]["version_id"]]["priority"]))
                           for r, s in ranked[:RERANK_POOL] if r in passages), key=lambda item: -item[1])
        queues = {search: weighted(ranked) for search, ranked in hits.items()}
        chosen: Dict[int, Dict[str, Any]] = {}
        sections: Dict[tuple, int] = {}
        while len(chosen) < limit and any(queues.values()):
            for search, queue in queues.items():
                while queue and len(chosen) < limit:
                    rowid, score = queue.pop(0)
                    passage = passages[rowid]
                    section = (passage["version_id"], *passage["section"])
                    if rowid in chosen or sections.get(section, 0) >= PER_SECTION or _repeats(passage, chosen):
                        continue
                    sections[section] = sections.get(section, 0) + 1
                    chosen[rowid] = {**passage, "score": round(score, 5), "search": search,
                                     "source": scope[passage["version_id"]]}
                    break
        return list(chosen.values())


def _repeats(passage: Dict[str, Any], chosen: Dict[int, Dict[str, Any]]) -> bool:
    words = set(_TERM.findall(passage["text"].casefold()))
    for other in chosen.values():
        theirs = set(_TERM.findall(other["text"].casefold()))
        if len(words & theirs) > 0.8 * max(1, min(len(words), len(theirs))):
            return True
    return False


def _terms(text: str) -> List[str]:
    return list(dict.fromkeys(t for t in _TERM.findall(str(text).casefold()) if t not in intent._STOP))[:16]


def _match(terms: Sequence[str], joiner: str) -> str:
    """An FTS5 expression of quoted words: nothing the user typed is read as query syntax."""
    return joiner.join(f'"{term}"' for term in terms)
