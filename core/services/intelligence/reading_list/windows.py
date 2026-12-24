"""Suggested reading ranges: the shortest, densest stretches that cover the most terms.

Pure functions over ``Hit`` records (no database). For each source, every unit
(page, pseudo-page or minute) that has a hit starts a candidate, which is
extended over later hit units while the span stays within ``max_span`` — O(H·k).

Ranking, in order:
1. more distinct terms (partial coverage is kept, just ranked lower);
2. higher mean strength, compared in buckets of ``BUCKET`` so tiny score
   differences do not beat a shorter range;
3. shorter span;
4. more hits per unit.

A candidate is suppressed when an already-kept range in the same source covers
all its terms at least as strongly and either lies inside it or overlaps at least
half of it — so a 2-page range wins over the 10-page range around it — or when
every hit unit in it already lies inside such kept ranges (a range bridging two
kept ranges adds nothing).
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Tuple

from core.services.intelligence.reading_list.models import Hit, strength

BUCKET = 0.05
REPEAT_BONUS, REPEAT_CAP = 0.02, 0.10
MAX_HITS_PER_RANGE = 40


def term_strength(strengths: List[float]) -> float:
    """A term's strength in a range: its best hit, plus a small bonus for repeats."""
    if not strengths:
        return 0.0
    return min(1.0, max(strengths) + min(REPEAT_CAP, REPEAT_BONUS * (len(strengths) - 1)))


def bucket(value: float) -> int:
    return int(round(value / BUCKET + 1e-9))


def rank_ranges(hits: Iterable[Hit], *, max_span: int, min_unique_terms: int = 1, limit: int = 40,
                snap_to_section: bool = False, cancel: Callable[[], bool] = lambda: False) -> List[Dict[str, Any]]:
    units: Dict[str, Dict[int, List[Hit]]] = defaultdict(lambda: defaultdict(list))
    for hit in hits:
        if hit.unit is not None:
            units[hit.source_id][hit.unit].append(hit)
    candidates: List[Tuple] = []
    for source_id, per_unit in units.items():
        if cancel():
            return []
        candidates.extend(_candidates(source_id, per_unit, max_span, min_unique_terms, snap_to_section))
    candidates.sort(key=lambda c: c[0])
    sorted_units = {source_id: sorted(per_unit) for source_id, per_unit in units.items()}
    kept: List[Tuple] = []
    for candidate in candidates:
        if not _redundant(candidate, kept, sorted_units[candidate[1]]):
            kept.append(candidate)
            if len(kept) >= limit:
                break
    return [_window(units[c[1]], c) for c in kept]


def _candidates(source_id: str, per_unit: Dict[int, List[Hit]], max_span: int, min_terms: int, snap: bool):
    """Small tuples (sort key, source, start, end, terms, mean bucket): a long book yields many."""
    units = sorted(per_unit)
    result = []
    for i, start in enumerate(units):
        strengths: Dict[int, List[float]] = defaultdict(list)
        count, sections = 0, set()
        for end in units[i:]:
            if end - start + 1 > max_span:
                break
            for hit in per_unit[end]:
                strengths[hit.term].append(strength(hit))
                count += 1
                if hit.section:
                    sections.add(hit.section.split(" > ")[0])
            if snap and len(sections) > 1:
                break                                  # the range would cross into another section
            if len(strengths) < min_terms:
                continue
            mean = sum(term_strength(v) for v in strengths.values()) / len(strengths)
            span = end - start + 1
            key = (-len(strengths), -bucket(mean), span, -count / span, source_id, start)
            result.append((key, source_id, start, end, frozenset(strengths), bucket(mean)))
    return result


def _redundant(candidate: Tuple, kept: List[Tuple], hit_units: List[int]) -> bool:
    """Nothing new: a kept range covers it (``_covers``), or every hit unit in it already lies
    inside kept ranges of the same source with all its terms at least as strongly."""
    relevant = [k for k in kept if k[1] == candidate[1] and candidate[4] <= k[4] and k[5] >= candidate[5]]
    if not relevant:
        return False
    if any(_covers(k, candidate) for k in relevant):
        return True
    start, end = candidate[2], candidate[3]
    inside = hit_units[bisect_left(hit_units, start):bisect_right(hit_units, end)]
    return all(any(k[2] <= unit <= k[3] for k in relevant) for unit in inside)


def _covers(kept: Tuple, candidate: Tuple) -> bool:
    _k, source, start, end, terms, level = kept
    _c, c_source, c_start, c_end, c_terms, c_level = candidate
    if source != c_source or not c_terms <= terms or level < c_level:
        return False
    overlap = min(end, c_end) - max(start, c_start) + 1
    if overlap <= 0:
        return False
    inside = c_start <= start and end <= c_end
    return inside or overlap * 2 >= c_end - c_start + 1


def _window(per_unit: Dict[int, List[Hit]], candidate: Tuple) -> Dict[str, Any]:
    _key, source_id, start, end, _terms, _level = candidate
    inside = [hit for unit in sorted(per_unit) if start <= unit <= end for hit in per_unit[unit]]
    strengths: Dict[int, List[float]] = defaultdict(list)
    for hit in inside:
        strengths[hit.term].append(strength(hit))
    per_term = {term: round(term_strength(values), 4) for term, values in strengths.items()}
    span = end - start + 1
    ordered = sorted(inside, key=lambda h: (h.unit, -strength(h)))
    sections = {h.section.split(" > ")[0] for h in inside if h.section}
    best: Dict[str, Dict[str, Any]] = {}
    for hit in sorted(inside, key=lambda h: -strength(h)):
        best.setdefault(str(hit.term), {"kind": hit.kind, "via": hit.via, "score": hit.score, "threshold": hit.threshold,
                                        "entity_name": hit.entity_name, "unit": hit.unit, "artifact_id": hit.artifact_id})
    return {
        "best": best,
        "source_id": source_id, "start": start, "end": end, "span": span, "unit_kind": inside[0].unit_kind,
        "terms": sorted(per_term), "term_strength": {str(k): v for k, v in per_term.items()},
        "term_hits": {str(k): len(v) for k, v in strengths.items()},
        "strength": round(sum(per_term.values()) / len(per_term), 4), "hit_count": len(inside),
        "density": round(len(inside) / span, 3),
        "hits": [h.artifact_id for h in ordered[:MAX_HITS_PER_RANGE]],
        "jump_artifact_id": ordered[0].artifact_id,
        "section": next(iter(sections)) if len(sections) == 1 else "",
    }


def coverage_text(window: Dict[str, Any], total_terms: int) -> str:
    return f"{len(window['terms'])}/{total_terms}"
