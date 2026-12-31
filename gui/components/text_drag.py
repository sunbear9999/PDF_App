"""Left button in the PDF viewer: a drag that starts on text selects it, a click does what is under the pointer.

Which of the two it is shows only once the mouse moves, so links and notes open on release. That way a
selection can also start on a link or inside a highlight. A drag that starts beside the text moves the page.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication

# How far from a word still counts as "on the text", in heights of that word: covers the gaps between
# words and lines, and a start just before the first letter.
BESIDE, ABOVE = 1.0, 0.5


def on_text(words, x: float, y: float) -> bool:
    for x0, y0, x1, y1, *_ in words:
        height = y1 - y0
        if x0 - BESIDE * height <= x <= x1 + BESIDE * height and y0 - ABOVE * height <= y <= y1 + ABOVE * height:
            return True
    return False


class TextDragController(QObject):
    def __init__(self, viewer) -> None:
        super().__init__(viewer)
        self.viewer = viewer
        self._start = None                      # (place on screen, place on the page) while the button is down
        self._words, self._words_of = [], -1       # of the page last pointed at

    def is_text(self, scene_pos) -> bool:
        viewer = self.viewer
        page, item = viewer.annot_manager._get_page_at_pos(scene_pos)
        if page < 0 or item is None or not viewer._doc_valid():
            return False
        local = item.mapFromScene(scene_pos)
        return on_text(self._page_words(page), local.x() / viewer.base_zoom, local.y() / viewer.base_zoom)

    def _page_words(self, page: int) -> list:
        if self._words_of != page:
            try:
                self._words = self.viewer.doc.load_page(page).get_text("words")
            except Exception:                   # a damaged page: nothing to select
                self._words = []
            self._words_of = page
        return self._words

    def forget(self) -> None:
        """Another document, or the same one with recognised text, is shown now."""
        self._start, self._words, self._words_of = None, [], -1

    # ------------------------------------------------------------- the button

    def press(self, event, scene_pos) -> None:
        self._start = (event.position().toPoint(), scene_pos)

    def move(self, event) -> bool:
        """True while the press is still open: it became a selection, or may still become one."""
        if self._start is None:
            return False
        place, scene_pos = self._start
        if not event.buttons() & Qt.MouseButton.LeftButton:
            self._start = None                  # released outside the window
            return False
        if (event.position().toPoint() - place).manhattanLength() >= QApplication.startDragDistance():
            self._start = None
            manager = self.viewer.annot_manager
            self.viewer.note_hits.clear()
            self.viewer.link_hover.clear(history=False)
            self.viewer.viewport().setCursor(Qt.CursorShape.IBeamCursor)
            manager.start_selection_at(scene_pos)
            manager.update_selection(event)
        return True

    def release(self):
        """The place that was clicked, or None when this was no click on text or a link."""
        start, self._start = self._start, None
        return None if start is None else start[1]
