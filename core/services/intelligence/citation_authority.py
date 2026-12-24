"""Authority keys of in-text legal citations, and which one is the document's own citation.

The key lets a citation be grouped with others to the same case or statute in its
document and found again in other sources; the self-citation ("2025 SDSC 14" in that
judgment's own caption) is where another document's citation of the same key leads.
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from core.services.extraction.legal_citation_patterns import authority_key
from core.services.extraction.neutral_citations import CAPTION_BLOCKS, self_citation_key
from core.services.extraction.pdf_layout_parser import parse_block_id

LEGAL_TYPES = {"legal", "legal_short", "statute"}


def citation_authorities(index, source: dict) -> Tuple[Dict[str, str], Optional[str]]:
    """(authority key per citation id, id of the citation the document gives itself)."""
    keys: Dict[str, str] = {}
    caption, everywhere = [], []
    for cite in getattr(index, "in_text_citations", []) or []:
        if cite.citation_type not in LEGAL_TYPES:
            continue
        key = cite.resolved_authority_key or authority_key(cite.raw_text)
        if not key:
            continue
        keys[cite.citation_id] = key
        position = parse_block_id(getattr(cite.location, "block_id", "") or "") or (10 ** 6, 0)
        place = (position[0], position[1], cite.location.char_start or 0, cite.citation_id, key)
        everywhere.append(place)
        if position[0] == 0 and position[1] < CAPTION_BLOCKS and key.startswith("neutral|"):
            caption.append(place)
    title = source.get("title") or source.get("path") or ""
    own = self_citation_key(title, [place[-1] for place in sorted(caption)])
    # Its caption occurrence, else its first occurrence (a title can name it when the caption is long).
    own_id = next((place[-2] for place in sorted(caption) + sorted(everywhere) if own and place[-1] == own), None)
    return keys, own_id
