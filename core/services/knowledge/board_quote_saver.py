"""Highlight the source for quotes the user accepted from suggested board changes.

Each quote is saved as a linked note (``ReferenceNoteService``), so the highlight, its position and who wrote
the note are recorded the same way as a highlight the user makes. A search passage often covers several
recorded blocks and cannot carry a position by itself, so the quote is placed in the one sentence, block or
transcript segment that contains it. When there is no such place the caller gets the reason and adds the card
without a highlight. Runs off Qt: placing a quote reads the PDF page.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from core.services.intelligence.anchor_text_locator import text_key

UNITS = ("sentence", "block", "transcript_segment")
STEP_ID = "write_board_changes"


class BoardQuoteSaver:
    manages_project_locks = True            # every save takes the project locks itself, for that quote only

    def __init__(self, notes):
        self.notes = notes                  # ReferenceNoteService

    @property
    def db(self):
        return self.notes.db

    @property
    def project_manager(self):
        return self.notes.project_manager

    def save_quotes(self, quotes: List[Dict[str, Any]], trace_id: str = "", project=None) -> Dict[str, Dict[str, Any]]:
        """``{card id: {"highlight": row, "existing": bool} or {"reason": text}}``. One failure never stops the rest."""
        project = tuple(project or self.notes.project_identity)
        units: Dict[Any, List[Dict[str, Any]]] = {}
        results = {}
        for quote in quotes:
            try:
                results[quote["id"]] = self._save(quote, trace_id, project, units)
            except (ValueError, KeyError, OSError) as error:
                results[quote["id"]] = {"reason": str(error) or "The place in the source could not be recorded."}
        return results

    def _save(self, quote, trace_id, project, units) -> Dict[str, Any]:
        reference, preview = self._place(quote, units)
        existing = self._existing(preview["anchor"]["source_path"], quote["text"])
        if existing:
            return {"highlight": existing, "existing": True}
        note = quote.get("note") or ""
        saved = self.notes.save(
            reference, note, expected_token=preview["token"], expected_project=project,
            request_id=self._request_id(quote["id"]),
            origin={"kind": "assistant", "trace_id": trace_id, "step_id": STEP_ID,
                    "suggested_text": quote.get("suggested_note", note)})
        return {"highlight": self.project_manager.get_highlight(saved["highlight_id"]), "existing": False}

    @staticmethod
    def _request_id(card_id: str) -> str:
        """The same suggestion always asks for the same highlight, so a repeated click cannot make two."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"papyrus:{card_id}"))

    def _existing(self, path: str, text: str) -> Optional[Dict[str, Any]]:
        wanted = text_key(text)
        return next((row for row in self.project_manager.iter_highlights(path)
                     if text_key(row.get("text_content")) == wanted), None)

    # -- finding a recorded place ----------------------------------------------------
    def _place(self, quote, units):
        source = quote.get("source") or {}
        problem = None
        for artifact_id in self._candidates(source, quote["text"], units):
            reference = {"artifact_id": artifact_id, "source_id": source.get("source_id"),
                         "source_title": source.get("doc_name") or "", "quote": quote["text"]}
            try:
                return reference, self.notes.prepare(reference)
            except ValueError as error:
                problem = problem or error
        raise problem or ValueError("These words appear more than once in the source, or run across two text blocks.")

    def _candidates(self, source, text, units):
        if source.get("artifact_id"):
            yield source["artifact_id"]
        source_id = source.get("source_id")
        if not source_id:
            return
        wanted, page = text_key(text), source.get("page")
        for kind in UNITS:
            if (source_id, kind) not in units:
                units[source_id, kind] = [(row["artifact_id"], (row.get("locator") or {}).get("page"), text_key(row.get("exact_text")))
                                          for row in self.notes.artifacts.get_all_artifacts(
                                              source_id, {"artifact_type": kind, "status": "complete"})]
            found = [(identity, at) for identity, at, words in units[source_id, kind] if wanted in words]
            same_page = [item for item in found if page is not None and item[1] == page]
            found = same_page or found
            if len(found) == 1:
                yield found[0][0]
