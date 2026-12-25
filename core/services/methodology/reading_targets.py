"""Where a citation or document opens in Papyrus's readers.

A citation names a document version, a passage and the passage's blocks, so it opens the
edition it was made from even after the document was replaced or indexed again. When that is
impossible the target says why instead of opening something else.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List

from core.models.source_anchor_models import (
    AnchorGranularity, AnchorSpan, NavigationPrecision, SourceNavigationTarget)
from core.services.methodology.document_reader import block_from_record

GONE = "This citation's document is no longer in the Methodology Library. The passage text is kept with the answer."
MIN_MATCH = 20                 # shorter text could be anywhere
OLDER = "This citation comes from an earlier copy of the document; that copy is shown."


class ReadingTargets:
    def __init__(self, library: Any) -> None:
        self.library, self.db = library, library.db

    def citation(self, card: Dict[str, Any]) -> SourceNavigationTarget:
        """``card`` is the citation kept with the chat message (``citations.methodology_card``)."""
        version = self.library.version(str(card.get("version_id") or ""))
        source = self.library.source(version["source_id"]) if version else None
        if source is None or source["removed"]:
            return self._nowhere(card, GONE)
        path = self.library.files.path(version["file_name"])
        if not os.path.isfile(path):
            return self._nowhere(card, "The library's copy of this document is missing. Attach the file again to open it.")
        reason = "" if source["current_version"] == version["id"] else OLDER
        passage = self.library.passage(str(card.get("passage_id") or ""))
        spans, precision = (passage["spans"], NavigationPrecision.EXACT) if passage else (
            self._find(version["id"], str(card.get("text") or "")), NavigationPrecision.REPAIRED)
        if not spans:
            return self._target(card.get("passage_id", ""), source, version, path, [], NavigationPrecision.COARSE,
                                "The exact passage could not be placed; the document is opened at the cited page.",
                                page=card.get("page_index"))
        return self._target(card.get("passage_id", ""), source, version, path, spans, precision, reason)

    def document(self, source_id: str) -> SourceNavigationTarget:
        """The start of a library document."""
        source = self.library.source(source_id)
        if source is None or source["removed"] or not source["path"] or not os.path.isfile(source["path"]):
            return self._nowhere({}, (source or {}).get("error") or GONE)
        version = self.library.version(source["current_version"])
        first = self.db.row("SELECT block FROM blocks WHERE version_id=? ORDER BY idx LIMIT 1", (version["id"],))
        spans = []
        if first and source["source_type"] != "pdf":
            spans = [{"block_id": json.loads(first["block"])["block_id"], "char_start": 0, "char_end": None}]
        return self._target(source_id, source, version, source["path"], spans, NavigationPrecision.COARSE, "", page=0)

    def snapshot(self, path: str) -> Dict[str, Any]:
        """Blocks for the text reader, in the shape project sources use."""
        version = self.db.row("SELECT * FROM versions WHERE file_name=?", (os.path.basename(path or ""),))
        if version is None:
            raise ValueError("This document is no longer in the Methodology Library.")
        blocks = [block_from_record(r, version["id"]) for r in self.db.block_texts(version["id"])]
        if not blocks:
            raise ValueError("This document has not been indexed yet. Open the Methodology Library to see its status.")
        return {"blocks": blocks, "source_id": version["source_id"], "source_path": path,
                "source_type": version["source_type"], "source_hash": version["checksum"],
                "blocks_hash": version["blocks_hash"]}

    # ----------------------------------------------------------- pieces
    def _target(self, target_id, source, version, path, spans, precision, reason, page=None) -> SourceNavigationTarget:
        is_pdf = version["source_type"] == "pdf"
        anchors = self._pdf_spans(path, version, spans, page) if is_pdf else self._text_spans(version, spans)
        return SourceNavigationTarget(
            artifact_id=str(target_id), precision=precision, source_path=path, source_type=version["source_type"],
            granularity=AnchorGranularity.CHAR_RANGE if spans else AnchorGranularity.PAGE,
            source_id=source["id"], spans=tuple(anchors), reason=reason)

    def _text_spans(self, version, spans) -> List[AnchorSpan]:
        """The text reader highlights a span only when its wording is still the wording cited."""
        texts = {r["block_id"]: r["text"] for r in self.db.block_texts(version["id"])} if spans else {}
        found = []
        for span in spans:
            text, start = texts.get(span["block_id"], ""), span["char_start"]
            end = len(text) if span["char_end"] is None else span["char_end"]
            found.append(AnchorSpan(block_id=span["block_id"], char_start=start, char_end=end, quote=text[start:end]))
        return found

    def _pdf_spans(self, path, version, spans, page) -> List[AnchorSpan]:
        if not spans:
            return [AnchorSpan(page_index=int(page or 0))]
        from core.services.intelligence.pdf_anchor_geometry import PdfAnchorGeometry
        records = {r["block_id"]: r for r in self.db.block_texts(version["id"])}
        geometry, found = PdfAnchorGeometry(), []
        for span in spans:
            record = records.get(span["block_id"])
            block = block_from_record(record, version["id"]) if record else None
            anchor = AnchorSpan(page_index=span.get("page"), block_id=span["block_id"],
                                char_start=span["char_start"], char_end=span["char_end"])
            rects, _precision = geometry.rects_for_span(path, anchor, block, NavigationPrecision.EXACT)
            found.append(AnchorSpan(page_index=span.get("page"), block_id=span["block_id"],
                                    char_start=span["char_start"], char_end=span["char_end"],
                                    rects=tuple(tuple(float(v) for v in rect) for rect in rects)))
        return found

    def _find(self, version_id: str, text: str) -> List[Dict[str, Any]]:
        """Re-place a passage whose id changed when the document was indexed by a newer reader."""
        if len(text) < MIN_MATCH:
            return []
        records = self.db.block_texts(version_id)
        whole = [(r, r["text"].find(text)) for r in records if text in r["text"]]
        if whole:
            hits = whole[:1] if len(whole) == 1 else []
        else:
            counts: Dict[str, int] = {}
            for record in records:
                counts[record["text"]] = counts.get(record["text"], 0) + 1
            hits = [(r, 0) for r in records if len(r["text"]) >= MIN_MATCH and counts[r["text"]] == 1 and r["text"] in text]
            if sum(len(r["text"]) for r, _start in hits) < len(text) / 2:
                hits = []
        return [{"block_id": r["block_id"], "char_start": start, "char_end": start + min(len(text), len(r["text"])),
                 "page": r["page"]} for r, start in hits]

    @staticmethod
    def _nowhere(card: Dict[str, Any], reason: str) -> SourceNavigationTarget:
        return SourceNavigationTarget(artifact_id=str(card.get("passage_id") or ""),
                                      precision=NavigationPrecision.MISSING_SOURCE, reason=reason)


__all__ = ["ReadingTargets", "GONE", "OLDER"]
