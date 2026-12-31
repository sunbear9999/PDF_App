"""Click and hover on project highlights in the PDF viewer.

Hover shows a read-only peek after a short delay; a click opens the small note box. Hit-testing
uses the rects the highlight layer already loaded for each page, so no pixmap item is made
clickable and a lookup costs only the highlights on that page.
"""
from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtWidgets import QLabel

from gui.components.note_popover import open_note_popover

HOVER_DELAY_MS = 300
PEEK_WIDTH = 280


class NoteHitController(QObject):
    def __init__(self, ctx, viewer, layer):
        super().__init__(viewer)
        self.ctx, self.viewer, self.layer = ctx, viewer, layer
        self.peek = QLabel(viewer.viewport())
        self.peek.setObjectName("NotePeek")
        self.peek.setWordWrap(True)
        self.peek.setTextFormat(Qt.TextFormat.PlainText)
        self.peek.setMaximumWidth(PEEK_WIDTH)
        self.peek.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.peek.setStyleSheet("#NotePeek { background: palette(tool-tip-base); color: palette(tool-tip-text);"
                                " border: 1px solid palette(mid); border-radius: 6px; padding: 5px 7px; }")
        self.peek.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(HOVER_DELAY_MS)
        self.timer.timeout.connect(self._show_peek)
        self.hover, self.hover_pos = None, QPoint()

    def _hits(self, scene_pos):
        page_index, page_item = self.viewer.annot_manager._get_page_at_pos(scene_pos)
        if page_index == -1 or page_item is None:
            return [], -1, None
        local = page_item.mapFromScene(scene_pos)
        zoom = self.viewer.base_zoom
        return self.layer.hits_at(page_index, local.x() / zoom, local.y() / zoom), page_index, page_item

    def anchor_for(self, hit, page_item):
        """The highlight's bounding box in viewport coordinates."""
        zoom, box = self.viewer.base_zoom, QRectF()
        for rect in hit.get("rects") or []:
            box = box.united(QRectF(rect[0] * zoom, rect[1] * zoom, (rect[2] - rect[0]) * zoom, (rect[3] - rect[1]) * zoom))
        scene = page_item.mapToScene(box).boundingRect()
        return self.viewer.mapFromScene(scene).boundingRect()

    def is_over(self, scene_pos):
        return bool(self._hits(scene_pos)[0])

    def press(self, scene_pos):
        hits, _page, page_item = self._hits(scene_pos)
        if not hits:
            return False
        self.clear()
        return open_note_popover(self.ctx, self.viewer.viewport(), highlight_ids=[h["highlight_id"] for h in hits],
                                 anchor=self.anchor_for(hits[0], page_item)) is not None

    def move(self, scene_pos, view_pos):
        hits, _page, _item = self._hits(scene_pos)
        hit = hits[0] if hits else None
        if hit is None:
            self.clear()
            return False
        if self.hover is None or hit.get("highlight_id") != self.hover.get("highlight_id"):
            self.peek.hide()
            self.hover = hit
            self.timer.start()
        self.hover_pos = QPoint(view_pos)
        self.viewer.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        return True

    def clear(self):
        self.timer.stop()
        self.peek.hide()
        self.hover = None

    def _show_peek(self):
        popover = getattr(self.viewer.viewport(), "_note_popover", None)
        if self.hover is None or (popover is not None and popover.isVisible()):
            return
        text = (self.hover.get("preview") or "").strip()
        self.peek.setText(text if text else "Highlight without a note — click to add one")
        self.peek.adjustSize()
        host = self.viewer.viewport()
        x = max(4, min(self.hover_pos.x() + 12, host.width() - self.peek.width() - 4))
        y = self.hover_pos.y() + 18
        if y + self.peek.height() > host.height() - 4:
            y = self.hover_pos.y() - self.peek.height() - 8
        self.peek.move(x, max(4, y))
        self.peek.show()
        self.peek.raise_()
