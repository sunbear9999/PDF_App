"""Offscreen acceptance: page fetches stay off Qt; preview, jump and Back."""
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer, QPointF, QPoint
from PySide6.QtWidgets import QApplication, QGraphicsView, QGraphicsScene, QGraphicsRectItem

from core.events.event_bus import EventBus
from gui.components.document_link_layer import DocumentLinkLayer
from gui.components.link_hover_controller import LinkHoverController
from .test_document_links import links

APP = QApplication.instance() or QApplication([])


def wait_for(predicate, timeout_ms=4000):
    loop, poll, timeout = QEventLoop(), QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(5)
    timeout.start(timeout_ms)
    loop.exec()
    poll.stop()
    assert predicate()


@pytest.fixture
def viewer(links):
    view = QGraphicsView()
    scene = QGraphicsScene(view)
    scene.setSceneRect(0, 0, 600, 1800)
    view.setScene(scene)
    page = QGraphicsRectItem(0, 0, 600, 840)
    scene.addItem(page)
    view.pdf_path = links.project_manager.get_source_record('s')['path']
    view.page_pixmaps, view.base_zoom = [page], 1.0
    view.annot_manager = SimpleNamespace(_get_page_at_pos=lambda pos: (0, page))
    view.jumps = []
    view._jump_to_location = lambda p, rects: view.jumps.append((p, rects))
    view.places = SimpleNamespace(to=lambda _path, finish, **_options: finish())
    bus = EventBus()
    ctx = SimpleNamespace(bus=bus, document_link_service=links)
    view.link_layer = DocumentLinkLayer(ctx, view)
    view.link_hover = LinkHoverController(ctx, view, view.link_layer)
    view.resize(640, 500)
    view.show()
    yield view
    view.link_layer.clear()
    wait_for(lambda: not view.link_layer.runner.busy)
    view.close()
    view.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_worker_geometry_click_preview_back_and_invalidation(viewer, links):
    calls = []
    original = links.page_links
    def recording(*args, **kwargs):
        calls.append(threading.get_ident())
        return original(*args, **kwargs)
    links.page_links = recording
    layer, hover = viewer.link_layer, viewer.link_hover
    layer.draw(0, viewer.page_pixmaps[0])
    wait_for(lambda: bool(layer.rows.get(0)) and not layer.runner.busy)
    assert calls and all(t != threading.get_ident() for t in calls)
    hit = next(row for row in layer.rows[0] if row['kind'] == 'note')
    x0, y0, x1, y1 = hit['rects'][0]
    point = QPointF((x0+x1)/2, (y0+y1)/2)
    assert layer.hit_at(point) == hit
    hover.move(point)
    assert hover.timer.isActive() and not hover.card.isVisible()
    hover.preview()
    assert hover.card.isVisible()
    assert '<note>' in hover.card.text.toPlainText()
    viewer.verticalScrollBar().setValue(200)
    assert hover.click(point)
    assert viewer.jumps == [(1, hit['target_rects'])]
    viewer.verticalScrollBar().setValue(900)
    layer._changed()
    assert hover.history  # a refresh must not erase reading position
    hover.back()
    assert viewer.verticalScrollBar().value() == 200
    wait_for(lambda: not layer.runner.busy)
    hover.card.show_hit(hit, QPoint(-500, -500))
    assert hover.card.pos().x() >= hover.card.screen().availableGeometry().left()
    layer.clear()
    assert not hover.card.isVisible() and not hover.history


def test_project_close_discards_pending_links(viewer, links):
    viewer.link_layer.draw(0, viewer.page_pixmaps[0])
    viewer.link_layer.ctx.bus.project_clearing_started.emit(None, None)
    wait_for(lambda: not viewer.link_layer.runner.busy)
    assert not viewer.link_layer.rows and not viewer.link_layer.pending


def test_grouped_citation_previews_and_jumps_to_each_reference(viewer):
    layer, hover = viewer.link_layer, viewer.link_hover
    first = {"page": 0, "rects": [[70, 70, 100, 85]], "kind": "citation", "label": "Reference 2",
             "source_artifact_id": "group", "target_artifact_id": "reference:2",
             "preview_text": "Second reference text", "target_page": 1, "target_rects": [[10, 20, 100, 40]]}
    second = {**first, "label": "Reference 5", "target_artifact_id": "reference:5",
              "preview_text": "Fifth reference text", "target_page": 3}
    layer.rows[0] = [first, second]
    point = QPointF(80, 75)
    assert hover.click(point) and not viewer.jumps
    assert hover.card.targets.count() == 2
    hover.card.targets.setCurrentIndex(1)
    assert hover.card.text.toPlainText() == second["preview_text"]
    hover.jump()
    assert viewer.jumps == [(3, second["target_rects"])]


def test_next_and_previous_mention_walk_the_entity_and_continue_from_the_arrival(viewer):
    first = {"page": 0, "rects": [[10, 10, 50, 20]], "kind": "entity", "source_artifact_id": "m1",
             "target_page": 0, "target_rects": [[10, 40, 50, 50]], "previous_page": 0,
             "previous_rects": [[10, 70, 50, 80]], "next_mention_id": "m2", "previous_mention_id": "m3"}
    second = {**first, "rects": [[10, 40, 50, 50]], "source_artifact_id": "m2", "target_rects": [[10, 70, 50, 80]],
              "previous_rects": [[10, 10, 50, 20]], "next_mention_id": "m3", "previous_mention_id": "m1"}
    viewer.link_layer.rows[0] = [first, second]
    hover = viewer.link_hover
    hover.move(QPointF(20, 15))
    assert hover.entity_hit is first
    hover.next_mention()
    assert viewer.jumps[-1] == (0, [[10, 40, 50, 50]]) and hover.entity_hit is second
    hover.next_mention()
    assert viewer.jumps[-1] == (0, [[10, 70, 50, 80]])
    hover.entity_hit = second
    hover.previous_mention()
    assert viewer.jumps[-1] == (0, [[10, 10, 50, 20]]) and hover.entity_hit is first
    assert hover.history          # jumps are recorded for Back
