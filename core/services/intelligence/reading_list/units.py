"""Where a piece of evidence sits, in units a reader can turn to.

* PDFs and other paged sources: the PDF page index (shown 1-based, with the printed
  page label when the layout found one: "p. 45 (PDF 52)").
* Text without pages (EPUB, DOCX, HTML): pseudo-pages of ``PSEUDO_PAGE_WORDS`` words,
  counted over the source's sentences in document order (shown "≈p. 12").
* Audio and video: whole minutes from the transcript segment's start ("12:00").

Regions come from the layout (``structure.region`` on sentences, ``region`` on
mentions) and are folded into the four the Reading list filters on.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Optional, Tuple

from core.services.intelligence.reading_list.models import UNIT_MINUTE, UNIT_PAGE, UNIT_PSEUDO

PSEUDO_PAGE_WORDS = 300
MEDIA_TYPES = {"audio", "video", "media"}
_REGION_ALIASES = {"note": "notes", "notes": "notes", "footnote": "notes", "endnote": "notes",
                   "references": "references", "reference": "references", "bibliography": "references",
                   "appendix": "appendix", "body": "body"}


def region_of(row: Dict[str, Any]) -> str:
    meta = row.get("metadata") or {}
    raw = meta.get("region") or (meta.get("structure") or {}).get("region") or "body"
    return _REGION_ALIASES.get(str(raw).lower(), str(raw).lower())


class UnitResolver:
    """Per-build cache: evidence rows, pseudo-page maps and printed labels are read once."""

    def __init__(self, db: Any, sources: Dict[str, Dict[str, Any]]) -> None:
        self.db, self.sources = db, sources
        self._pseudo: Dict[str, Dict[str, int]] = {}
        self._labels: Dict[Tuple[str, int], str] = {}
        self._evidence: Dict[str, Optional[Dict[str, Any]]] = {}

    def is_media(self, source_id: str) -> bool:
        source = self.sources.get(source_id) or {}
        return str(source.get("source_type") or "").lower() in MEDIA_TYPES

    def unit_kind(self, source_id: str) -> str:
        if self.is_media(source_id):
            return UNIT_MINUTE
        return UNIT_PAGE if self._paged(source_id) else UNIT_PSEUDO

    def locate(self, row: Dict[str, Any]) -> Tuple[Optional[int], str]:
        """(unit, unit kind) for an evidence row (sentence, block, segment or entity mention)."""
        source_id = row.get("source_id") or ""
        locator = row.get("locator") or {}
        if self.is_media(source_id):
            start = locator.get("start")
            if start is None:
                start = (self._evidence_row(row).get("locator") or {}).get("start")
            return (int(float(start) // 60) if isinstance(start, (int, float)) else None), UNIT_MINUTE
        page = locator.get("page")
        if isinstance(page, int) and page >= 0:
            return page, UNIT_PAGE
        word_offset = (row.get("metadata") or {}).get("word_offset")
        if type(word_offset) is int and word_offset >= 0:
            return word_offset // PSEUDO_PAGE_WORDS, UNIT_PSEUDO
        sentence_id = row["artifact_id"] if row.get("artifact_type") == "sentence" else \
            (row.get("metadata") or {}).get("evidence_artifact_id") or ""
        return self._pseudo_map(source_id).get(sentence_id), UNIT_PSEUDO

    def label(self, source_id: str, unit: int, kind: str) -> str:
        if kind == UNIT_MINUTE:
            return f"{unit}:00"
        if kind == UNIT_PSEUDO:
            return f"≈p. {unit + 1}"
        printed = self._printed(source_id, unit)
        return f"p. {printed} (PDF {unit + 1})" if printed and printed != str(unit + 1) else f"p. {unit + 1}"

    def span_label(self, source_id: str, start: int, end: int, kind: str) -> str:
        if start == end:
            return self.label(source_id, start, kind)
        if kind == UNIT_MINUTE:
            return f"{start}:00–{end + 1}:00"
        if kind == UNIT_PSEUDO:
            return f"≈pp. {start + 1}–{end + 1}"
        first, last = self._printed(source_id, start), self._printed(source_id, end)
        pdf = f"PDF {start + 1}–{end + 1}"
        return f"pp. {first}–{last} · {pdf}" if first and last else f"pp. {start + 1}–{end + 1}"

    # ------------------------------------------------------------- internals
    def _paged(self, source_id: str) -> bool:
        source = self.sources.get(source_id) or {}
        kind = str(source.get("source_type") or "").lower()
        return kind in {"pdf", "image", ""} or str(source.get("path") or "").lower().endswith(".pdf")

    def _evidence_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        identity = (row.get("metadata") or {}).get("evidence_artifact_id") or ""
        if identity not in self._evidence:
            self._evidence[identity] = self.db.get_artifact(identity) if identity else None
        return self._evidence[identity] or {}

    def _pseudo_map(self, source_id: str) -> Dict[str, int]:
        if source_id not in self._pseudo:
            words, mapping = 0, {}
            rows = self.db._conn.execute(
                "SELECT artifact_id, exact_text FROM intelligence_artifacts WHERE source_id=? "
                "AND artifact_type='sentence' AND status='complete' ORDER BY rowid", (source_id,)).fetchall()
            for identity, text in rows:
                mapping[identity] = words // PSEUDO_PAGE_WORDS
                words += len(str(text or "").split())
            self._pseudo[source_id] = mapping
        return self._pseudo[source_id]

    def _printed(self, source_id: str, page: int) -> str:
        key = (source_id, page)
        if key not in self._labels:
            try:
                row = self.db._conn.execute(
                    "SELECT json_extract(metadata_json, '$.structure.printed_page_label') FROM intelligence_artifacts "
                    "WHERE source_id=? AND artifact_type='sentence' AND json_extract(locator_json, '$.page')=? "
                    "AND json_extract(metadata_json, '$.structure.printed_page_label') IS NOT NULL LIMIT 1",
                    (source_id, page)).fetchone()
            except sqlite3.Error:
                row = None
            self._labels[key] = str(row[0]) if row and row[0] not in (None, "") else ""
        return self._labels[key]
