"""Recommended additional sources: cited works that match the concepts.

Pool: the bibliography entries (``citation_entry``) and notes (``document_note``)
of every source in scope, read uncapped. The same work cited by several documents
is one recommendation: entries are clustered by DOI, else by normalised title,
year and first author (fuzzy title ≥ ``CLUSTER_CUTOFF`` inside the same
year/author bucket).

Signals for each term:
* **title** — the term (or a matched entity's name or alias) appears in the
  title, or the embedded title is close in meaning (``title_scores``);
* **context** — an in-text citation or note marker pointing at the work sits in
  the same paragraph as a hit for the term.

Ranking: more terms matched, then more context passages, then the best title
cosine, then more citing sources, then whether a citation sits inside one of the
suggested reading ranges.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from core.services.intelligence.reading_list.known_works import norm_doi, norm_title
from core.services.intelligence.reading_list.models import Hit

CLUSTER_CUTOFF = 92
MAX_CONTEXT = 10
MAX_ENTRY_IDS = 10
ENTRY_TYPES = ("citation_entry", "document_note")


def first_author(authors: Any) -> str:
    first = (authors or [""])[0] if isinstance(authors, list) else str(authors or "")
    if isinstance(first, dict):
        first = first.get("family") or first.get("last") or first.get("name") or ""
    first = str(first).strip()
    surname = first.split(",")[0] if "," in first else (first.split() or [""])[-1]
    return re.sub(r"[^\w]", "", surname.casefold())


class Recommender:
    def __init__(self, artifact_service: Any, db: Any, cancel: Callable[[], bool] = lambda: False) -> None:
        self.artifact_service, self.db, self.cancel = artifact_service, db, cancel
        self.clusters: Dict[str, Dict[str, Any]] = {}
        self._buckets: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    # ------------------------------------------------------------- collect
    def collect(self, source_ids: Iterable[str], hits: List[Hit], term_names: Dict[int, Set[str]],
                title_scores: Dict[str, Dict[int, float]]) -> None:
        blocks: Dict[Tuple[str, str], Set[int]] = defaultdict(set)
        for hit in hits:
            if hit.block:
                blocks[(hit.source_id, hit.block)].add(hit.term)
        for source_id in source_ids:
            if self.cancel():
                return
            entries = self._entries(source_id)
            if not entries:
                continue
            for entry in entries.values():
                cluster = self._cluster_for(entry)
                self._title_signals(cluster, entry, term_names, title_scores)
            for marker, entry_id in self._markers(source_id):
                entry = entries.get(entry_id)
                if entry is None:
                    continue
                cluster = self.clusters[entry["_cluster"]]
                cluster["citing_passages"] += 1
                cluster["citing_sources"].add(source_id)
                locator = marker.get("locator") or {}
                terms = blocks.get((source_id, str(locator.get("block_id") or "")))
                if terms:
                    cluster["context_terms"].update(terms)
                    if len(cluster["context"]) < MAX_CONTEXT:
                        page = locator.get("page")
                        cluster["context"].append({"marker_id": marker["artifact_id"], "source_id": source_id,
                                                   "page": page if isinstance(page, int) else None,
                                                   "text": str(marker.get("exact_text") or "")[:80],
                                                   "terms": sorted(terms)})
                    cluster["context_count"] += 1

    def _entries(self, source_id: str) -> Dict[str, Dict[str, Any]]:
        entries = {}
        for kind in ENTRY_TYPES:
            for row in self.artifact_service.get_all_artifacts(source_id, {"artifact_type": kind, "status": "complete"}):
                if row.get("review_state") not in {"rejected", "superseded"}:
                    entries[row["artifact_id"]] = row
        return entries

    def _markers(self, source_id: str):
        """(marker row, entry id) for in-text citations and note markers of the source."""
        assigned = self.db.citation_assignments(source_id) or {}
        notes = dict(self.db._conn.execute(
            "SELECT e.source_artifact_id, e.target_artifact_id FROM intelligence_artifact_edges e "
            "JOIN intelligence_artifacts m ON m.artifact_id=e.source_artifact_id "
            "WHERE m.source_id=? AND m.artifact_type='note_reference' AND m.status='complete' "
            "AND e.edge_type='refers_to_note'", (source_id,)).fetchall())
        targets = {**{k: v for k, v in assigned.items() if v}, **notes}
        for kind in ("in_text_citation", "note_reference"):
            for marker in self.artifact_service.get_all_artifacts(source_id, {"artifact_type": kind, "status": "complete"}):
                entry_id = targets.get(marker["artifact_id"])
                if entry_id:
                    yield marker, entry_id

    def _cluster_for(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        meta = entry.get("metadata") or {}
        title = norm_title(meta.get("title")) or norm_title(entry.get("exact_text"))[:120]
        year, author = str(meta.get("year") or "")[:4], first_author(meta.get("authors"))
        doi = norm_doi(meta.get("doi"))
        key = f"doi:{doi}" if doi else f"t:{title}|{year}|{author}"
        if key not in self.clusters and not doi and title:
            key = self._fuzzy_key(title, year, author) or key
        if key not in self.clusters:
            self.clusters[key] = {"key": key, "title": meta.get("title") or "", "raw": str(entry.get("exact_text") or "")[:300],
                                  "authors": list(meta.get("authors") or [])[:6], "year": year, "doi": meta.get("doi") or "",
                                  "url": meta.get("url") or "", "entry_ids": [], "sources": set(), "title_terms": {},
                                  "context_terms": set(), "context": [], "context_count": 0, "citing_passages": 0,
                                  "citing_sources": set(), "norm_title": title}
            self._buckets[(year, author)].append(key)
        cluster = self.clusters[key]
        if len(cluster["entry_ids"]) < MAX_ENTRY_IDS:
            cluster["entry_ids"].append(entry["artifact_id"])
        cluster["sources"].add(entry.get("source_id") or "")
        entry["_cluster"] = key
        return cluster

    def _fuzzy_key(self, title: str, year: str, author: str) -> Optional[str]:
        from rapidfuzz import fuzz
        for key in self._buckets.get((year, author), []):
            if fuzz.token_sort_ratio(title, self.clusters[key]["norm_title"]) >= CLUSTER_CUTOFF:
                return key
        return None

    @staticmethod
    def _title_signals(cluster, entry, term_names, title_scores) -> None:
        title = norm_title((entry.get("metadata") or {}).get("title") or entry.get("exact_text"))
        padded = f" {title} "
        for term, names in term_names.items():
            for name in names:
                folded = norm_title(name)
                if folded and f" {folded} " in padded:
                    cluster["title_terms"][term] = {"via": "words", "name": name, "score": 1.0}
                    break
        for term, score in (title_scores.get(entry["artifact_id"]) or {}).items():
            current = cluster["title_terms"].get(term)
            if current is None or (current["via"] == "meaning" and score > current["score"]):
                cluster["title_terms"][term] = {"via": "meaning", "name": "", "score": round(score, 4)}

    # --------------------------------------------------------------- rank
    def ranked(self, *, ranges: List[Dict[str, Any]], min_citing: int = 0, year_from: Optional[int] = None,
               year_to: Optional[int] = None, known=None, hide_known: bool = False, limit: int = 30):
        result = []
        for cluster in self.clusters.values():
            terms = set(cluster["title_terms"]) | cluster["context_terms"]
            if not terms or cluster["citing_passages"] < min_citing or not _in_years(cluster["year"], year_from, year_to):
                continue
            badge = known.badge(cluster) if known is not None else ""
            if hide_known and badge:
                continue
            in_range = any(_inside(c, ranges) for c in cluster["context"])
            best_title = max((t["score"] for t in cluster["title_terms"].values() if t["via"] == "meaning"), default=0.0)
            out = {key: value for key, value in cluster.items() if key not in {"sources", "citing_sources", "norm_title",
                                                                               "context_terms"}}
            out.update(terms=sorted(terms), context_terms=sorted(cluster["context_terms"]),
                       title_terms={str(k): v for k, v in cluster["title_terms"].items()},
                       citing_sources=len(cluster["citing_sources"]), source_ids=sorted(cluster["sources"]),
                       in_range=in_range, best_title_score=best_title, known=badge,
                       jump_artifact_id=(cluster["context"][0]["marker_id"] if cluster["context"] else cluster["entry_ids"][0]))
            result.append(out)
        result.sort(key=lambda r: (-len(r["terms"]), -r["context_count"], -r["best_title_score"],
                                   -r["citing_sources"], not r["in_range"], r["title"].casefold()))
        return result[:limit]


def _in_years(year: str, low: Optional[int], high: Optional[int]) -> bool:
    if low is None and high is None:
        return True
    if not year.isdigit():
        return False
    return (low is None or int(year) >= low) and (high is None or int(year) <= high)


def _inside(context: Dict[str, Any], ranges: List[Dict[str, Any]]) -> bool:
    page = context.get("page")
    return page is not None and any(r["source_id"] == context["source_id"] and r["unit_kind"] == "page"
                                    and r["start"] <= page <= r["end"] for r in ranges)
