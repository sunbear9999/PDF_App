"""A page viewer's half of "follow what I'm reading".

Publishes ``GuiEvent.READING_POSITION_CHANGED`` (path and page, coalesced while
scrolling) and answers ``GuiIntent.SHOW_READING_SPOT`` by briefly marking
rectangles on a page, optionally scrolling to them. Marks use the palette's
highlight colour and disappear on their own; they never touch the source file.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRectF, QTimer
from PySide6.QtGui import QBrush, QColor, QPalette, QPen
from PySide6.QtWidgets import QGraphicsRectItem

from core.events.domains.gui_events import GuiEvent, GuiIntent, ReadingPositionPayload

PUBLISH_DELAY_MS = 200     # scrolling passes many pages: announce where the reader settles
MARK_MS = 1600
MARK_ALPHA = 90
MARK_Z = 1100              # above page images and link underlines, below the selection menu
MARK_PEN_WIDTH = 2


class ReadingPositionReporter(QObject):
    def __init__(self, ctx, viewer) -> None:
        super().__init__(viewer)
        self.ctx, self.viewer, self.page, self.marks = ctx, viewer, 0, []
        self.publish_timer = QTimer(self)
        self.publish_timer.setSingleShot(True)
        self.publish_timer.setInterval(PUBLISH_DELAY_MS)
        self.publish_timer.timeout.connect(self._publish)
        self.mark_timer = QTimer(self)
        self.mark_timer.setSingleShot(True)
        self.mark_timer.setInterval(MARK_MS)
        self.mark_timer.timeout.connect(self.clear_marks)
        self.bus = getattr(ctx, "bus", None)
        if self.bus is not None:
            self.bus.gui_action_requested.connect(self._on_gui)
            self.bus.source_switched.connect(self._on_switched)

    def page_changed(self, page: int) -> None:
        self.page = max(0, int(page or 0))
        self.publish_timer.start()

    def document_loaded(self) -> None:
        self.marks = []               # the scene was cleared with the old document
        self.page_changed(0)

    def _path(self) -> str:
        return getattr(self.viewer, "pdf_path", "") or ""

    def _publish(self) -> None:
        doc = getattr(self.viewer, "doc", None)
        if self.bus is None or not self._path() or doc is None:
            return
        try:
            count = len(doc)
        except Exception:
            return                    # closed while the timer ran
        self.bus.gui_action_requested.emit(GuiEvent.READING_POSITION_CHANGED, ReadingPositionPayload(
            source_path=self._path(), page=min(self.page, max(count - 1, 0)), page_count=count))

    def _on_switched(self, _event, payload) -> None:
        if getattr(payload, "path", "") == self._path():
            self.publish_timer.start()    # a tab switch back to this source: say where it is

    def _on_gui(self, event, payload) -> None:
        if event == GuiIntent.SHOW_READING_SPOT and getattr(payload, "source_path", "") == self._path():
            self.show_spot(payload.page, payload.rects, scroll=payload.scroll)

    def show_spot(self, page: int, rects, *, scroll: bool = False) -> None:
        items = getattr(self.viewer, "page_pixmaps", [])
        if not 0 <= page < len(items):
            return
        if scroll:
            self.viewer._jump_to_location(page, [list(r) for r in rects] or None)
        self.clear_marks()
        target = items[page] or self.viewer.page_placeholders[page]
        colour = self.viewer.palette().color(QPalette.ColorRole.Highlight)
        fill = QColor(colour)
        fill.setAlpha(MARK_ALPHA)
        zoom = self.viewer.base_zoom
        for x0, y0, x1, y1 in rects:
            box = target.mapToScene(QRectF(x0 * zoom, y0 * zoom, (x1 - x0) * zoom, (y1 - y0) * zoom)).boundingRect()
            mark = QGraphicsRectItem(box.adjusted(-2, -1, 2, 1))
            mark.setBrush(QBrush(fill))
            mark.setPen(QPen(colour, MARK_PEN_WIDTH))
            mark.setZValue(MARK_Z)
            self.viewer.scene.addItem(mark)
            self.marks.append(mark)
        self.mark_timer.start()

    def clear_marks(self) -> None:
        for mark in self.marks:
            try:
                if mark.scene():
                    mark.scene().removeItem(mark)
            except RuntimeError:
                pass                  # deleted with the scene when a document loaded
        self.marks = []
