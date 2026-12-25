"""Data Select: charts are offered as chart cards / vision approximation, from every viewer."""
import io
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QLabel, QPushButton, QStackedWidget, QWidget

from core.events.domains.data_dock_events import DataDockIntent
from core.models.data_dock_models import DataGridState, DataProvenance
from core.registries.data_provider_registry import DataProviderRegistry
from core.services.data.data_dock_service import DataDockService
from core.services.data.pdf_data_selection_service import PdfDataSelectionResult, PdfDataSelectionService
from gui.components import capture_actions, region_capture_tool
from gui.components.dialogs.capture_action_dialog import (
    ACTION_APPROXIMATE, ACTION_SAVE, ACTION_TABLE, CaptureActionDialog, default_actions,
)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class Signal:
    def __init__(self):
        self.calls, self.slots = [], []

    def emit(self, *args):
        self.calls.append(args)
        for slot in list(self.slots):
            slot(*args)

    def connect(self, slot):
        self.slots.append(slot)


def png(kind):
    img = Image.new("RGB", (400, 300), "white")
    draw = ImageDraw.Draw(img)
    if kind == "chart":
        draw.line((40, 260, 380, 260), fill="black", width=3)
        draw.line((40, 20, 40, 260), fill="black", width=3)
        for i, h in enumerate([120, 80, 200, 60]):
            draw.rectangle((70 + i * 75, 260 - h, 120 + i * 75, 260), fill=[(31, 119, 180), (255, 127, 14),
                                                                            (44, 160, 44), (214, 39, 40)][i])
    else:
        for r in range(6):
            draw.line((20, 20 + r * 50, 380, 20 + r * 50), fill="black", width=2)
        for c in range(5):
            draw.line((20 + c * 90, 20, 20 + c * 90, 270), fill="black", width=2)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def selection(kind="chart", table=None, **context):
    prov = DataProvenance(source_path="/src/paper.pdf", pdf_path="/src/paper.pdf", page_number=3,
                          bounding_box_coordinates=[[0, 0, 10, 10]])
    return PdfDataSelectionResult(kind, prov, png("chart"), table_state=table, context=context)


class FakeRunner:
    def __init__(self):
        self.action_complete, self.error, self.finished = Signal(), Signal(), Signal()
        self.trace_id = "trace-1"


def make_ctx(result=None):
    saved, synced, tracked = [], [], []
    registry = DataProviderRegistry()
    service = PdfDataSelectionService(DataDockService(None, registry, None), registry)

    def start_runner(runner, **_):
        runner.action_complete.emit({"chart_analysis_result": result or {
            "title": "Scores", "category_title": "Model",
            "series": [{"name": "Accuracy", "points": [{"label": "A", "value": 81.0}, {"label": "B", "value": 87.2}]}]}})
        runner.finished.emit()

    ctx = SimpleNamespace(
        bus=SimpleNamespace(data_dock_action_requested=Signal(), data_dock_state_changed=Signal()),
        media_asset_service=SimpleNamespace(save=lambda data, mime, meta: saved.append(meta) or "asset-1"),
        workspace_service=SimpleNamespace(sync_delta=lambda delta: synced.append(delta)),
        data_dock_service=SimpleNamespace(_track=lambda state: tracked.append(state)),
        data_provider_registry=registry, pdf_data_selection_service=service,
        workflow_runner_service=SimpleNamespace(prepare_runner=lambda bp, inputs: FakeRunner(), start_runner=start_runner),
        project_manager=None, ontology_registry=None, dock_manager=None,
    )
    return ctx, saved, synced, tracked


@pytest.fixture(autouse=True)
def no_board(monkeypatch):
    monkeypatch.setattr(capture_actions, "open_board", lambda: None)


def test_dialog_defaults_follow_kind_but_keep_every_choice(app):
    table = DataGridState(dataset_id="d", name="t", headers=["a", "b"], rows=[["1", "2"]])
    assert default_actions(selection("chart"), "llava") == {ACTION_SAVE, ACTION_APPROXIMATE}
    assert default_actions(selection("chart"), "") == {ACTION_SAVE}
    assert default_actions(selection("table", table), "llava") == {ACTION_TABLE}
    assert default_actions(selection("table"), "llava") == {ACTION_SAVE}       # raster table: no cells
    assert default_actions(selection("unsupported"), "") == {ACTION_SAVE}
    dialog = CaptureActionDialog(selection("table", table), "llava")
    assert dialog.boxes[ACTION_SAVE].isEnabled() and dialog.boxes[ACTION_APPROXIMATE].isEnabled()
    dialog.boxes[ACTION_TABLE].setChecked(False)
    dialog.boxes[ACTION_SAVE].setChecked(True)           # the user overrides a misread "table"
    assert dialog.chosen() == {ACTION_SAVE}
    no_model = CaptureActionDialog(selection("chart"), "")
    assert not no_model.boxes[ACTION_APPROXIMATE].isEnabled() and not no_model.boxes[ACTION_TABLE].isEnabled()
    assert no_model.chosen() == {ACTION_SAVE}


def test_chart_card_and_approximation_without_the_data_dock_route(app):
    ctx, saved, synced, tracked = make_ctx()
    node = capture_actions.run_actions(ctx, selection("chart"), {ACTION_SAVE, ACTION_APPROXIMATE}, "llava")
    first = synced[0].nodes[0]
    assert first is node and first.entity_type == "entity.chart" and first.node_type_id == "workspace.node.chart"
    assert first.entity_properties["data_dock"]["raw_chart"]["asset_id"] == "asset-1"
    assert first.entity_properties["title"] == "Chart — paper.pdf, p. 4" and first.page_num == 3
    assert saved[0]["kind"] == "data_select_crop"
    intents = [call[0] for call in ctx.bus.data_dock_action_requested.calls]
    assert DataDockIntent.LOAD_SELECTION not in intents       # never dumped into the dock as a table
    assert intents == [DataDockIntent.LOAD_DATASET]            # only the approximated data goes there
    state = tracked[0]
    assert state.headers == ["Model", "Accuracy"] and state.rows == [["A", "81"], ["B", "87.2"]]
    assert state.cell_provenance["0:1"]["evidence_status"] == "estimated"
    estimate = synced[-1].nodes[0].entity_properties["data_dock"]
    assert estimate["estimated"] is True and estimate["snapshot"]["rows"] == state.rows
    assert capture_actions._RUNNERS == set()


def test_table_goes_to_the_dock_only_when_chosen(app):
    ctx, _saved, synced, _ = make_ctx()
    table = DataGridState(dataset_id="d", name="t", headers=["a", "b"], rows=[["1", "2"]])
    capture_actions.run_actions(ctx, selection("table", table), {ACTION_TABLE})
    assert [c[0] for c in ctx.bus.data_dock_action_requested.calls] == [DataDockIntent.LOAD_SELECTION]
    assert synced == []


def test_video_card_title_uses_the_time(app):
    sel = selection("chart", source_title="talk.mp4", timestamp=83.4)
    sel.provenance.page_number = None
    assert capture_actions.card_title(sel) == "Chart — talk.mp4, at 1:23"


def test_inspect_image_classifies_pictures_from_any_viewer():
    registry = DataProviderRegistry()
    service = PdfDataSelectionService(DataDockService(None, registry, None), registry)
    prov = DataProvenance(source_path="/v/talk.mp4", source_type="video")
    chart = service.inspect_image(png("chart"), prov, context={"timestamp": 5.0})
    assert chart.selection_type == "chart" and chart.table_state is None and chart.context["timestamp"] == 5.0
    assert service.inspect_image(png("table"), prov).selection_type == "table"


def drag(widget, start, end):
    for kind, point, buttons in ((QMouseEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton),
                                 (QMouseEvent.Type.MouseMove, end, Qt.MouseButton.LeftButton),
                                 (QMouseEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton)):
        event = QMouseEvent(kind, QPointF(point), QPointF(widget.mapToGlobal(point)), Qt.MouseButton.LeftButton,
                            buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)


def test_overlay_reports_rect_maps_still_frames_and_cancels(app):
    parent = QWidget()
    parent.resize(400, 300)
    overlay = region_capture_tool.RegionSelectOverlay(parent)
    got = []
    overlay.selected.connect(got.append)
    drag(overlay, QPoint(10, 10), QPoint(12, 12))            # too small: ignored
    drag(overlay, QPoint(10, 20), QPoint(110, 220))
    assert got == [QRect(QPoint(10, 20), QPoint(110, 220)).normalized()]
    still = QImage(800, 300, QImage.Format.Format_RGB32)     # fitted to 400x150, centred vertically
    framed = region_capture_tool.RegionSelectOverlay(parent, still)
    assert framed.to_source(QRect(0, 75, 200, 75)) == QRect(0, 0, 400, 150)
    cancelled = []
    framed.cancelled.connect(lambda: cancelled.append(True))
    QApplication.sendEvent(framed, __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
        QMouseEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    assert cancelled == [True]
    parent.deleteLater()


class FakeHost(QWidget):
    def __init__(self, viewer, source_type, path):
        super().__init__()
        self._ctx, self.stacked = None, QStackedWidget(self)
        self.stacked.addWidget(viewer)
        self._active_viewer, self._current_source_type, self.current_source_path = viewer, source_type, path


def test_tool_captures_from_an_image_viewer_at_full_resolution(app, monkeypatch):
    viewer = QWidget()
    viewer.scene = QGraphicsScene()
    viewer.view = QGraphicsView(viewer.scene, viewer)
    viewer.view.resize(300, 200)
    pixmap = QPixmap(1200, 800)
    pixmap.fill(QColor("white"))
    viewer._pixmap_item = QGraphicsPixmapItem(pixmap)
    viewer._pixmap_item.setScale(0.25)                        # shown at 300x200
    viewer.scene.addItem(viewer._pixmap_item)
    viewer.capture_region = lambda rect: region_capture_tool.image_crop(viewer, rect)
    host = FakeHost(viewer, "image", "/img/plot.png")
    seen = []
    monkeypatch.setattr(capture_actions, "handle_capture", lambda ctx, sel, parent: seen.append(sel))
    tool = region_capture_tool.RegionCaptureTool(host)
    tool.button.setChecked(True)
    assert tool.overlay is not None and tool.overlay.parentWidget() is viewer.view.viewport()
    image, _ = tool.grab(viewer, viewer.view.viewport(), viewer.view.mapFromScene(0, 0, 100, 50).boundingRect(), None)
    assert image.width() >= 390                                # full-resolution pixels, not the 100px view
    tool._selected(QRect(0, 0, 60, 40))
    assert tool.overlay is None and not tool.button.isChecked()
    assert seen and seen[0].provenance.source_path == "/img/plot.png" and seen[0].provenance.source_type == "image"


def test_tool_uses_a_still_frame_for_video_and_the_pdf_tool_for_pdfs(app, monkeypatch):
    video = QWidget()
    frame = QImage(640, 360, QImage.Format.Format_RGB32)
    frame.fill(QColor("white"))
    video.region_capture_frame = lambda: (frame, {"timestamp": 12.0, "source_title": "talk.mp4"})
    host = FakeHost(video, "video", "/v/talk.mp4")
    seen = []
    monkeypatch.setattr(capture_actions, "handle_capture", lambda ctx, sel, parent: seen.append(sel))
    tool = region_capture_tool.RegionCaptureTool(host)
    tool.button.setChecked(True)
    assert tool.overlay.still is frame and tool.overlay.parentWidget() is video
    tool._selected(QRect(0, 0, 320, 180))
    assert seen[0].context == {"timestamp": 12.0, "source_title": "talk.mp4"}
    pdf = QLabel()
    pdf.data_select_btn = QPushButton(pdf)
    pdf.data_select_btn.setCheckable(True)
    host._active_viewer = pdf
    tool.button.setChecked(True)
    assert pdf.data_select_btn.isChecked() and tool.overlay is None
    pdf.data_select_btn.setChecked(False)                      # Esc in the PDF viewer
    assert not tool.button.isChecked()


def test_data_dock_chart_selection_uses_the_shared_choices(app, monkeypatch):
    from gui.docks.data_dock import DataDockView
    seen = []
    monkeypatch.setattr(capture_actions, "handle_capture", lambda ctx, sel, parent: seen.append(sel.selection_type))
    fake = SimpleNamespace(app_context=None)
    DataDockView._handle_pdf_selection(fake, selection("chart"))
    DataDockView._handle_pdf_selection(fake, selection("unsupported"))
    assert seen == ["chart", "unsupported"]


def test_data_select_has_a_keyspec():
    from gui.managers.workspace_notes_key_specs import TIPS, workspace_notes_key_specs
    specs = {row[0] for row in workspace_notes_key_specs(lambda *row: row)}
    assert "viewer.data_select" in specs and "viewer.data_select" in TIPS
