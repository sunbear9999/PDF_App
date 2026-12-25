"""Find the source's own words for a quote a model wrote. The card always gets the source's wording.

The model may copy the quote or give only ``first words … last words``. Layout breaks, ligatures, case and
quote marks are ignored when comparing. A near copy (one word changed) is matched to the source sentence
it came from; anything else is reported as not found.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

from core.services.extraction.sentence_boundaries import split_sentences
from core.services.extraction.sentence_segmentation_service import normalize_with_offset_map

NEAR_COPY = 0.86
MIN_CHARS = 12
MAX_QUOTE_CHARS = 700
_SAME = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-"})
_GAP = re.compile(r"\s*(?:…|\.\.\.|\[\.\.\.\])\s*")


def _comparable(text: str) -> str:
    return text.translate(_SAME).lower() if len(text.lower()) == len(text) else text.translate(_SAME)


def _between(haystack: str, first: str, last: str) -> Optional[Tuple[int, int]]:
    start = haystack.find(first)
    while start >= 0:
        end = haystack.find(last, start + len(first))
        if end >= 0 and end + len(last) - start <= MAX_QUOTE_CHARS:
            return start, end + len(last)
        start = haystack.find(first, start + 1)
    return None


def find_in(passage: str, wanted: str) -> Tuple[str, bool]:
    """(the passage's wording, True when the model's copy was not exact), or ("", False)."""
    clean, _positions = normalize_with_offset_map(passage or "")
    target, _ = normalize_with_offset_map(str(wanted or "").strip().strip("\"“”'‘’ "))
    haystack, needle = _comparable(clean), _comparable(target).strip()
    if len(needle) < MIN_CHARS:
        return "", False
    start = haystack.find(needle)
    if start >= 0:
        return clean[start:start + len(needle)].strip(), False
    parts = [part for part in _GAP.split(needle) if len(part) >= 4]
    if len(parts) >= 2:
        span = _between(haystack, parts[0].rstrip(" ,;"), parts[-1].lstrip(" ,;"))
        if span:
            return clean[span[0]:span[1]].strip(), False
    best, score = "", 0.0
    for sentence in split_sentences(clean):
        ratio = SequenceMatcher(None, _comparable(sentence), needle, autojunk=False).ratio()
        if ratio > score:
            best, score = sentence, ratio
    return (best.strip(), True) if score >= NEAR_COPY else ("", False)


def match_quote(wanted: str, label: str, passages: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The passage and exact wording for a quote: the labelled passage first, then the others."""
    tag = str(label or "").strip().strip("[]").upper()
    ordered = sorted(passages, key=lambda block: str(block.get("label", "")).upper() != tag)
    fallback = None
    for block in ordered:
        text, corrected = find_in(block.get("text", ""), wanted)
        if text and not corrected:
            return {"text": text, "corrected": False, "passage": block}
        if text and fallback is None:
            fallback = {"text": text, "corrected": True, "passage": block}
    return fallback
