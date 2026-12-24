"""Style-aware candidate generation and explicit citation decisions.

The existing :class:`CitationMatcher` remains the scoring authority.  This
layer prevents weak fuzzy signals from competing against every bibliography
entry and records why each occurrence was accepted, left ambiguous, or could
not be linked.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Sequence, Tuple

from core.models.extraction_models import (
    BibliographyEntry, CitationMatch, CitationResolution, InTextCitation,
)
from core.services.extraction.author_year_citations import normalized_name
from core.services.extraction.citation_matcher import (
    AUTHORITY_CITATION_TYPES, authority_key,
)

RESOLVER_VERSION = "1.0"
_AUTHOR_TOKENS = re.compile(r"[^\W\d_]+", re.UNICODE)


class CitationResolver:
    def __init__(self, matcher) -> None:
        self._matcher = matcher

    def resolve(
        self, citation: InTextCitation, entries: Sequence[BibliographyEntry]
    ) -> Tuple[List[CitationMatch], List[CitationResolution]]:
        style = citation_style(citation)
        candidates = self._candidates(citation, entries, style)
        matches = self._matcher.match_all([citation], candidates)
        if matches:
            return matches, [
                self._decision(citation, match, style, candidates)
                for match in matches
            ]
        return [], [CitationResolution(
            in_text_citation_id=citation.citation_id,
            citation_style=style,
            state="unmatched",
            candidate_entry_ids=[entry.entry_id for entry in candidates],
            reason=("no candidates for citation style" if not candidates
                    else "no candidate cleared the style-specific threshold"),
        )]

    def _candidates(self, citation, entries, style):
        entries = list(entries)
        if style in {"numeric", "note_marker"}:
            return _numeric_candidates(citation.numeric_keys, entries)
        if style == "legal":
            key = citation.resolved_authority_key or authority_key(citation.raw_text)
            return [entry for entry in entries if key and authority_key(entry.raw_text) == key]
        if style == "author_year":
            return _author_year_candidates(citation, entries)
        return entries

    def _decision(self, citation, match, style, candidates):
        ranked = self._matcher.rank_ids(citation, candidates)
        score_by_id = {entry_id: score for entry_id, score in ranked}
        best = score_by_id.get(match.bibliography_entry_id, match.confidence)
        others = [score for entry_id, score in ranked if entry_id != match.bibliography_entry_id]
        margin = max(0.0, best - max(others, default=0.0))
        state = "ambiguous" if match.is_ambiguous else "accepted"
        return CitationResolution(
            in_text_citation_id=match.in_text_citation_id,
            citation_style=style,
            state=state,
            target_entry_id=None if match.is_ambiguous else match.bibliography_entry_id,
            confidence=match.confidence,
            margin=round(margin, 4),
            candidate_entry_ids=[entry.entry_id for entry in candidates],
            score_breakdown=dict(match.score_breakdown),
            reason=match.reason,
        )


def citation_style(citation: InTextCitation) -> str:
    if citation.citation_type in AUTHORITY_CITATION_TYPES | {"legal_short"}:
        return "legal"
    if citation.citation_type == "author_year":
        return "author_year"
    if citation.citation_type == "superscript" and citation.reference_role == "notes":
        return "note_marker"
    if citation.numeric_keys:
        return "numeric"
    return str(citation.citation_type or "unknown")


def _numeric_candidates(keys: Iterable[str], entries: Sequence[BibliographyEntry]):
    wanted = set()
    for key in keys:
        match = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", str(key))
        if match:
            wanted.update(str(value) for value in range(int(match[1]), int(match[2]) + 1))
        else:
            wanted.update(part.strip() for part in re.split(r"[,;]", str(key)) if part.strip())
    return [entry for entry in entries if entry.reference_number in wanted]


def _author_year_candidates(citation, entries):
    same_year = [entry for entry in entries if _years_compatible(citation.year, entry.year)]
    if not same_year:
        return []
    authors = set(_author_words(citation.author_keys))
    exact = [entry for entry in same_year
             if set(_author_words([entry.first_author_surname])) & authors]
    # Same-year candidates retain OCR/fuzzy surname recovery in CitationMatcher,
    # but an unrelated publication year can never win on surname alone.
    return exact or same_year


def _author_words(values: Iterable[str]):
    for value in values:
        yield from _AUTHOR_TOKENS.findall(normalized_name(value))


def _years_compatible(left, right) -> bool:
    if not left or not right or str(left)[:4] != str(right)[:4]:
        return False
    return not (len(str(left)) > 4 and len(str(right)) > 4 and str(left)[4:] != str(right)[4:])
