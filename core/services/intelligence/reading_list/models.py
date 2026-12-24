"""Reading list request and result records (plain data; JSON round-trips for saved lists).

A request is a set of concept terms plus filters. A result has three parts:
per-term matches, suggested reading ranges, and recommended additional sources.
Every result row carries the facts its "Info" explanation is built from, so the
explanation is deterministic and can be re-rendered from a saved list.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional

from core.services.intelligence import similarity_defaults as defaults

SCOPE_ENTITIES, SCOPE_GENERAL = "entities", "general"
KIND_ENTITY, KIND_CHUNK = "entity", "rag_chunk"
UNIT_PAGE, UNIT_PSEUDO, UNIT_MINUTE = "page", "pseudo_page", "minute"
DEFAULT_REGIONS = ("body", "appendix")
REGIONS = ("body", "appendix", "notes", "references")
MAX_TERMS = 12
MAX_TERM_CHARS = 160
MAX_SPAN = 50


@dataclass
class ConceptTerm:
    text: str
    scope: str = SCOPE_ENTITIES          # "entities": registered entities only; "general": any passage
    threshold: Optional[float] = None    # per-term override of the request threshold

    def clean(self) -> "ConceptTerm":
        text = " ".join(str(self.text or "").split())[:MAX_TERM_CHARS]
        scope = self.scope if self.scope in (SCOPE_ENTITIES, SCOPE_GENERAL) else SCOPE_ENTITIES
        threshold = defaults.clamp(self.threshold) if isinstance(self.threshold, (int, float)) else None
        return ConceptTerm(text, scope, threshold)


@dataclass
class ReadingListRequest:
    terms: List[ConceptTerm] = field(default_factory=list)
    threshold: float = defaults.PASSAGE
    max_span: int = 5
    min_unique_terms: int = 1
    source_ids: List[str] = field(default_factory=list)
    source_tags: List[str] = field(default_factory=list)
    regions: List[str] = field(default_factory=lambda: list(DEFAULT_REGIONS))
    hide_known: bool = False
    min_citing_passages: int = 0
    year_from: Optional[int] = None
    year_to: Optional[int] = None
    snap_to_section: bool = False
    max_ranges: int = 40
    max_sources: int = 30
    max_matches: int = 25

    def validated(self) -> "ReadingListRequest":
        """A copy with bounded, cleaned values; raises ValueError when no term is usable."""
        terms, seen = [], set()
        for term in self.terms or []:
            term = (term if isinstance(term, ConceptTerm) else ConceptTerm(**term)).clean()
            key = (term.text.casefold(), term.scope)
            if term.text and key not in seen:
                seen.add(key)
                terms.append(term)
        if not terms:
            raise ValueError("Add at least one concept to build a reading list.")
        if len(terms) > MAX_TERMS:
            raise ValueError(f"Use at most {MAX_TERMS} concepts at once.")
        regions = [r for r in self.regions or [] if r in REGIONS] or list(DEFAULT_REGIONS)
        return ReadingListRequest(
            terms=terms, threshold=defaults.clamp(self.threshold),
            max_span=max(1, min(MAX_SPAN, int(self.max_span or 1))),
            min_unique_terms=max(1, min(len(terms), int(self.min_unique_terms or 1))),
            source_ids=[str(s) for s in self.source_ids or [] if s], source_tags=[str(t) for t in self.source_tags or [] if t],
            regions=regions, hide_known=bool(self.hide_known),
            min_citing_passages=max(0, int(self.min_citing_passages or 0)),
            year_from=_year(self.year_from), year_to=_year(self.year_to), snap_to_section=bool(self.snap_to_section),
            max_ranges=max(1, min(100, int(self.max_ranges))), max_sources=max(1, min(100, int(self.max_sources))),
            max_matches=max(1, min(200, int(self.max_matches))))

    def term_threshold(self, index: int) -> float:
        own = self.terms[index].threshold
        return own if own is not None else self.threshold

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReadingListRequest":
        known = {f.name for f in fields(cls)}
        values = {key: value for key, value in dict(data or {}).items() if key in known}
        values["terms"] = [t if isinstance(t, ConceptTerm) else ConceptTerm(**{k: v for k, v in dict(t).items()
                                                                                 if k in ("text", "scope", "threshold")})
                           for t in values.get("terms") or []]
        return cls(**values)


def _year(value) -> Optional[int]:
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1000 <= year <= 2999 else None


@dataclass
class Hit:
    """One piece of evidence for one term: an entity mention or a similar passage."""
    term: int
    kind: str                       # KIND_ENTITY or KIND_CHUNK
    artifact_id: str
    source_id: str
    unit: Optional[int]             # PDF page index, pseudo-page or minute; None = not placeable
    unit_kind: str
    score: float
    threshold: float
    via: str = ""                   # exact | alias | meaning | similar wording | passage
    label: str = ""                 # printed page label when known
    region: str = "body"
    section: str = ""
    block: str = ""                 # layout block (paragraph) id: citations in it are "nearby"
    text: str = ""
    entity_id: str = ""
    entity_name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def strength(hit: Hit) -> float:
    """Entity and passage scores on one scale, measured from each term's own threshold:
    0.5 at the threshold, 1.0 at a perfect match."""
    span = 1.0 - hit.threshold
    above = (hit.score - hit.threshold) / span if span > 1e-9 else 1.0
    return 0.5 + 0.5 * max(0.0, min(1.0, above))
