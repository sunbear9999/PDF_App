"""Go to a place in a paper in one step, whether or not that paper is on screen.

Every jump runs through ``PdfJump.to``: when the paper is shown the place is shown at once, otherwise the paper is
opened and the viewer finishes the jump itself as soon as it has loaded. Nothing waits for a fixed time.
Other code asks with ``DocumentIntent.JUMP_TO_LOCATION`` (path or source_id, page_num, rects, annot_id).
"""
from __future__ import annotations

import os
from typing import Any, Callable, List, Optional

from PySide6.QtCore import QObject, QTimer

from core.events.domains.document_events import DocumentIntent, DocumentPayload


def same_file(one: Optional[str], other: Optional[str]) -> bool:
    if not one or not other:
        return False
    return one == other or os.path.normcase(os.path.realpath(one)) == os.path.normcase(os.path.realpath(other))


def whole_lines(rects: List[List[float]]) -> List[List[float]]:
    """Join the boxes of single words into one box per line. A second column stays apart."""
    lines: List[List[float]] = []
    for x0, y0, x1, y1 in rects:
        last = lines[-1] if lines else None
        height = y1 - y0
        if last and min(last[3], y1) - max(last[1], y0) > height / 2 and -height < x0 - last[2] < height * 2:
            last[:] = [min(last[0], x0), min(last[1], y0), max(last[2], x1), max(last[3], y1)]
        else:
            lines.append([x0, y0, x1, y1])
    return lines


class PdfJump(QObject):
    def __init__(self, viewer: Any) -> None:
        super().__init__(viewer)
        self.viewer = viewer
        self._finish: Optional[Callable[[], None]] = None     # what to show once the paper has loaded
        self._loaded = False
        self._highlight: Optional[tuple] = None               # (page, id) of a project highlight still being read
        viewer.project_highlights.page_loaded.connect(self._show_highlight)

    def to(self, path: Optional[str], finish: Callable[[], None], source_id: Optional[str] = None,
           *, remember: bool = True) -> None:
        """``remember`` lets Alt+Left return here; opening another paper always does."""
        self._finish, self._highlight = None, None            # a newer jump replaces one that is still waiting
        if not (path or source_id) or (same_file(path, self.viewer.pdf_path) and self._on_screen()):
            if remember:
                self.viewer.link_hover.remember()
            finish()
            return
        self._finish, self._loaded = finish, False
        # "Book" reading has no pages of the file, so the page view has to take a paper that is opened at a place.
        self.viewer.bus.document_action_requested.emit(DocumentIntent.OPEN, DocumentPayload(
            path=path, source_id=source_id, context={"at_page": True}))
        if not self._loaded:                                  # a missing file, or a source another viewer shows
            self._finish = None

    def document_loaded(self) -> None:
        self._loaded = True
        if self._finish is not None:
            QTimer.singleShot(0, self, self._run)             # after the other listeners and the layout

    def _run(self) -> None:
        finish, self._finish = self._finish, None
        if finish is not None:
            finish()

    def _on_screen(self) -> bool:
        viewer = self.viewer
        if not viewer._doc_valid() or not viewer.page_rects:
            return False
        return viewer.parentWidget() is None or not viewer.viewport().visibleRegion().isEmpty()

    def handle(self, payload: DocumentPayload) -> None:
        """A ``JUMP_TO_LOCATION`` request."""
        self.to(payload.path, lambda: self._place(payload.page_num, payload.rects, payload.annot_id), payload.source_id)

    def _place(self, page: Any, rects: Any, annot_id: Optional[str]) -> None:
        if page is None:
            return
        page = int(page)
        if annot_id:
            self.viewer.jump_to_annotation(page, annot_id)
            return
        rects = [list(rect)[:4] for rect in rects or [] if rect and len(rect) >= 4]
        if rects:
            self.viewer.reading_position.show_spot(page, whole_lines(rects), scroll=True)
        else:
            self.viewer._jump_to_location(page)

    def project_highlight(self, page: int, highlight_id: str) -> None:
        """A highlight kept in the project, not in the file. Its place may still be on its way."""
        self._highlight = (page, highlight_id)
        self._show_highlight(page)

    def _show_highlight(self, page: int) -> None:
        if self._highlight is None or self._highlight[0] != page:
            return
        hits = self.viewer.project_highlights.hits.get(page, ())
        rects = next((hit.get("rects") for hit in hits if hit.get("highlight_id") == self._highlight[1]), None)
        if rects:
            self._highlight = None
            self._place(page, rects, None)
