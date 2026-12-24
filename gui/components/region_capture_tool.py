"""Data Select for every source viewer: drag a rectangle, then choose what happens to it.

The PDF viewer keeps its own selection (it reads table cells from the text layer); the
shared toolbar button simply switches it on. Every other viewer gets an in-place overlay:

* a viewer may expose ``region_capture_surface()`` (the widget to draw on) and
  ``capture_region(rect) -> (QImage, context)`` for a full-resolution crop;
* a viewer that draws in a native window (video) exposes ``region_capture_frame() ->
  (QImage, context)``, or has a ``video_widget`` with a video sink; playback pauses and the
  still frame is shown for the selection (Qt 6 draws video in a native window that no
  widget can paint over);
* otherwise the visible pixels under the rectangle are captured.

The capture is classified (``PdfDataSelectionService.inspect_image``) and handed to
``capture_actions.handle_capture``: save as a chart card, approximate with a vision model, or both.
"""
from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QObject, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from core.models.data_dock_models import DataProvenance
from gui.components import capture_actions

MIN_SIDE = 8
FILL = QColor(20, 184, 166, 45)
EDGE = QColor(20, 184, 166)
SHADE = QColor(0, 0, 0, 70)


def png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data)


def surface_for(viewer):
    hook = getattr(viewer, "region_capture_surface", None)
    if callable(hook) and hook() is not None:
        return hook()
    for name in ("browser", "view"):
        widget = getattr(viewer, name, None)
        if widget is not None and hasattr(widget, "viewport"):
            return widget.viewport()
    return viewer


class RegionSelectOverlay(QWidget):
    """A transparent rubber band over ``parent``. With ``still`` it paints that picture
    (fitted, centred) and reports the selection in the picture's own pixels."""

    selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self, parent, still: QImage | None = None):
        super().__init__(parent)
        self.still = still
        self._start = self._end = None
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, still is None)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(parent.rect())
        parent.installEventFilter(self)
        self.show()
        self.raise_()
        self.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return False

    def still_rect(self) -> QRectF:
        """Where the still picture is drawn (aspect kept)."""
        if self.still is None or self.still.isNull():
            return QRectF(self.rect())
        scale = min(self.width() / self.still.width(), self.height() / self.still.height())
        w, h = self.still.width() * scale, self.still.height() * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def band(self) -> QRect:
        if self._start is None or self._end is None:
            return QRect()
        return QRect(self._start, self._end).normalized()

    def to_source(self, band: QRect) -> QRect:
        if self.still is None:
            return band
        area = self.still_rect()
        scale = self.still.width() / area.width()
        local = QRectF(band).intersected(area).translated(-area.topLeft())
        return QRect(int(local.x() * scale), int(local.y() * scale),
                     int(local.width() * scale), int(local.height() * scale))

    def paintEvent(self, _event):
        painter = QPainter(self)
        if self.still is not None:
            painter.fillRect(self.rect(), QColor(0, 0, 0))
            painter.drawImage(self.still_rect(), self.still)
        band = self.band()
        if band.isValid():
            painter.setBrush(QBrush(FILL))
            painter.setPen(QPen(EDGE, 2, Qt.PenStyle.DashLine))
            painter.drawRect(band)
        else:
            painter.fillRect(self.rect(), SHADE)
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "Drag around a chart or table · Esc cancels")
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = event.position().toPoint()
            self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._start is not None:
            self._end = event.position().toPoint()
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        self._end = event.position().toPoint()
        band = self.band()
        self._start = self._end = None
        if band.width() < MIN_SIDE or band.height() < MIN_SIDE:
            self.update()
            return
        self.selected.emit(self.to_source(band))
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class RegionCaptureTool(QObject):
    """The shared "▦ Data Select" button on SourceViewerHost and its overlay."""

    ACTION_ID = "viewer.data_select"

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.ctx = getattr(host, "_ctx", None)
        self.overlay = None
        self._viewer = None
        self._context = {}
        self._linked_pdf = None
        self.button = QPushButton("▦ Data Select")
        self.button.setCheckable(True)
        self.button.toggled.connect(self._on_toggled)
        if hasattr(host, "stacked"):
            host.stacked.currentChanged.connect(self._source_changed)

    @classmethod
    def install(cls, host, layout):
        tool = cls(host)
        layout.insertWidget(max(0, layout.count() - 1), tool.button)   # before the stretch
        from gui.components.artifact_actions import bind_artifact_action
        bind_artifact_action(tool.ctx, host, cls.ACTION_ID, "Data Select", tool.toggle,
                             mount="toolbar:source_viewer", widget=tool.button)
        return tool

    def toggle(self):
        self.button.setChecked(not self.button.isChecked())

    def _on_toggled(self, checked):
        viewer = getattr(self.host, "_active_viewer", None)
        pdf_button = getattr(viewer, "data_select_btn", None)
        if pdf_button is not None:            # the PDF viewer reads real table cells itself
            self._link_pdf(pdf_button)
            if pdf_button.isChecked() != checked:
                pdf_button.setChecked(checked)
            return
        if checked:
            self.start(viewer)
        else:
            self.stop()

    def _link_pdf(self, pdf_button):
        if self._linked_pdf is pdf_button:
            return
        self._linked_pdf = pdf_button
        pdf_button.toggled.connect(self._mirror_pdf)

    def _mirror_pdf(self, checked):
        if self.button.isChecked() != checked:
            self.button.blockSignals(True)
            self.button.setChecked(checked)
            self.button.blockSignals(False)

    # ── overlay ──
    def start(self, viewer):
        self.stop(uncheck=False)
        if viewer is None:
            self.button.setChecked(False)
            return
        self._viewer, still, self._context = viewer, None, {}
        frame_hook = getattr(viewer, "region_capture_frame", None)
        if not callable(frame_hook) and hasattr(getattr(viewer, "video_widget", None), "videoSink"):
            frame_hook = lambda: video_frame(viewer)   # noqa: E731 — video/audio players
        if callable(frame_hook):
            frame = frame_hook()
            if frame is not None and not frame[0].isNull():
                still, self._context = frame[0], dict(frame[1] or {})
        parent = viewer if still is not None else surface_for(viewer)
        self.overlay = RegionSelectOverlay(parent, still)
        self.overlay.selected.connect(self._selected)
        self.overlay.cancelled.connect(self.stop)

    def stop(self, uncheck=True):
        overlay, self.overlay = self.overlay, None
        if overlay is not None:
            overlay.hide()
            overlay.deleteLater()
        if uncheck:
            self._mirror_pdf(False)

    def _source_changed(self, *_):
        if self._linked_pdf is not None and self._linked_pdf.isChecked():
            self._linked_pdf.setChecked(False)
        self.stop()

    def _selected(self, rect: QRect):
        overlay, viewer = self.overlay, self._viewer
        still = overlay.still if overlay is not None else None
        surface = overlay.parentWidget() if overlay is not None else surface_for(viewer)
        if overlay is not None:
            overlay.hide()
        image, context = self.grab(viewer, surface, rect, still)
        self.stop()
        if image is None or image.isNull():
            capture_actions._notify("Nothing could be captured there.", "warning")
            return
        capture_actions.handle_capture(self.ctx, self.selection(viewer, image, rect, context), self.host)

    def grab(self, viewer, surface, rect, still):
        if still is not None:
            return still.copy(rect), dict(self._context)
        hook = getattr(viewer, "capture_region", None)
        if callable(hook):
            result = hook(rect)
            if result is not None:
                return result[0], dict(result[1] or {})
        return surface.grab(rect).toImage(), {}

    def selection(self, viewer, image, rect, context):
        host = self.host
        path = getattr(host, "current_source_path", "") or ""
        source_type = getattr(host, "_current_source_type", "") or ""
        if source_type == "__book__":
            source_type = getattr(host, "_previous_source_type", "") or source_type
        provenance = DataProvenance(
            source_id=getattr(viewer, "source_id", None) or None, source_path=path, source_type=source_type,
            pdf_path=path, bounding_box_coordinates=[[rect.x(), rect.y(), rect.right(), rect.bottom()]])
        data = png_bytes(image)
        service = getattr(self.ctx, "pdf_data_selection_service", None)
        if service is not None:
            return service.inspect_image(data, provenance, context=context)
        from core.services.data.pdf_data_selection_service import PdfDataSelectionResult
        return PdfDataSelectionResult("unsupported", provenance, data, context=dict(context))


# ── viewer hooks (kept here so the viewers only need one-line delegates) ──

def video_frame(player):
    """Pause ``player`` and return (current frame, context), or None without a picture."""
    widget = getattr(player, "video_widget", None)
    sink = widget.videoSink() if widget is not None and hasattr(widget, "videoSink") else None
    if sink is None:
        return None
    frame = sink.videoFrame()
    if not frame.isValid():
        return None
    media = getattr(player, "player", None)
    if media is not None:
        media.pause()
    image = frame.toImage()
    if image.isNull():
        return None
    path = getattr(player, "video_path", "") or ""
    return image, {"timestamp": (media.position() / 1000.0) if media is not None else None,
                   "source_title": path.replace("\\", "/").rsplit("/", 1)[-1]}


def image_crop(viewer, rect: QRect):
    """Crop the image viewer's picture at full resolution under a viewport rectangle."""
    item = getattr(viewer, "_pixmap_item", None)
    if item is None:
        return None
    scene_rect = viewer.view.mapToScene(rect).boundingRect()
    local = item.mapFromScene(scene_rect).boundingRect().intersected(QRectF(item.pixmap().rect()))
    if local.width() < 1 or local.height() < 1:
        return None
    return item.pixmap().copy(local.toAlignedRect()).toImage(), {}
