"""The Intelligence dock follows reading: scope, "On this page", page marks and the Review count."""
import sqlite3
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QGraphicsRectItem, QGraphicsScene, QGraphicsView, QWidget

from core.db.intelligence_db import IntelligenceDB
from core.events.domains.gui_events import GuiEvent, GuiIntent, ReadingPositionPayload
from core.models.intelligence_models import ArtifactRecord
from core.registries.intelligence_view_registry import IntelligenceViewRegistry, builtin_intelligence_views
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import DeterministicGraphAnalysisService
from core.services.intelligence.review_summary import ReviewSummaryService
from gui.icons import icon_name
from gui.components.reading_page_panel import ReadingPagePanel, page_groups, row_text
from gui.components.reading_position import ReadingPositionReporter
from gui.docks.intelligence_dock import IntelligenceDockWidget
from gui.registry.action_spec import ActionRegistry
from tests.gui.components.test_intelligence_paging_gui import wait_for

APP = QApplication.instance() or QApplication([])
HITS = [
    {"page": 4, "kind": "entity", "label": "Renée Vidal (Person)", "rects": [[10, 10, 60, 20]],
     "target_artifact_id": "e1", "preview_text": "Renée Vidal (Person)"},
    {"page": 4, "kind": "entity", "label": "Renée Vidal (Person)", "rects": [[10, 50, 60, 60]],
     "target_artifact_id": "e1", "preview_text": "Renée Vidal (Person)"},
    {"page": 4, "kind": "note", "label": "Note 3", "rects": [[70, 30, 72, 34]], "target_artifact_id": "n3",
     "preview_text": "3 See Roys 1939, 12.", "target_page": 9, "target_rects": [[5, 700, 300, 712]]},
    {"page": 4, "kind": "plugin_kind", "label": "Statute", "rects": [[1, 1, 2, 2]], "target_artifact_id": "x"},
]


class Bus(QObject):
    gui_action_requested = Signal(object, object)
    source_switched = Signal(object, object)
    intelligence_state_changed = Signal(object, object)
    project_clearing_started = Signal(object, object)
    status_message_requested = Signal(str, int)


def test_page_groups_dedupe_names_and_keep_reading_order():
    groups = page_groups(HITS)
    assert [g["title"] for g in groups] == ["Names", "Notes", "Other links"]
    name = groups[0]["rows"][0]
    assert name["count"] == 2 and len(name["rects"]) == 2 and row_text(name) == "Renée Vidal (Person)  ×2"
    assert row_text(groups[1]["rows"][0]) == "Note 3 — 3 See Roys 1939, 12."


@pytest.fixture
def panel():
    bus = Bus()
    calls = []
    service = SimpleNamespace(db=SimpleNamespace(_conn=object()), project_manager=SimpleNamespace(db_lock=None),
                              manages_project_locks=True,
                              page_links=lambda **kw: calls.append(kw) or [dict(h) for h in HITS])
    host = QWidget()
    widget = ReadingPagePanel(SimpleNamespace(bus=bus, document_link_service=service), host)
    host.show()
    yield widget, bus, calls
    widget.shutdown()
    host.close()


def test_panel_reads_the_page_being_read_and_points_at_items(panel):
    widget, bus, calls = panel
    spots, opened = [], []
    bus.gui_action_requested.connect(lambda event, payload: spots.append(payload)
                                     if event == GuiIntent.SHOW_READING_SPOT else None)
    widget.entity_requested.connect(lambda *args: opened.append(args))
    bus.gui_action_requested.emit(GuiEvent.READING_POSITION_CHANGED,
                                  ReadingPositionPayload(source_path="/docs/book.pdf", page=4, page_count=20))
    wait_for(lambda: widget.model.rowCount() == 3)
    assert calls == [{"source_path": "/docs/book.pdf", "page_indices": [4], "entities": True}]
    assert widget.where.text().startswith("p. 5 of 20 · book.pdf")
    names = widget.model.item(0)
    assert names.text() == "Names (1)"
    entity, note = names.child(0).index(), widget.model.item(1).child(0).index()
    widget.tree.clicked.emit(note)
    assert spots[-1] == ReadingPositionPayload.spot("/docs/book.pdf", 4, [[70, 30, 72, 34]], scroll=True)
    widget.tree.activated.emit(note)                   # go to the note itself, on page 10
    assert spots[-1].page == 9 and spots[-1].scroll
    widget.tree.activated.emit(entity)
    assert opened == [("e1", "Renée Vidal")]


def test_panel_explains_other_formats_and_reads_nothing_when_collapsed(panel):
    widget, bus, calls = panel
    bus.source_switched.emit(None, SimpleNamespace(path="/docs/a.epub", source_type="epub"))
    assert "PDF" in widget.hint.text() and widget.hint.isVisible()
    widget.set_expanded(False)
    bus.gui_action_requested.emit(GuiEvent.READING_POSITION_CHANGED, ReadingPositionPayload(source_path="/b.pdf", page=1))
    wait_for(lambda: not widget.load_timer.isActive())
    assert calls == []


def test_viewer_reports_its_page_and_marks_a_spot():
    bus = Bus()
    view = QGraphicsView()
    view.scene = QGraphicsScene(view)
    view.setScene(view.scene)
    page = QGraphicsRectItem(0, 0, 600, 800)
    view.scene.addItem(page)
    jumps, events = [], []
    view.page_pixmaps, view.page_placeholders, view.base_zoom = [page], [page], 1.5
    view.pdf_path, view.doc = "/docs/book.pdf", [object()]
    view._jump_to_location = lambda *args: jumps.append(args)
    bus.gui_action_requested.connect(lambda event, payload: events.append((event, payload)))
    reporter = ReadingPositionReporter(SimpleNamespace(bus=bus), view)
    reporter.document_loaded()
    wait_for(lambda: events)
    assert events[0] == (GuiEvent.READING_POSITION_CHANGED,
                         ReadingPositionPayload(source_path="/docs/book.pdf", page=0, page_count=1))
    bus.gui_action_requested.emit(GuiIntent.SHOW_READING_SPOT, ReadingPositionPayload.spot("/other.pdf", 0, [[1, 1, 5, 5]]))
    assert not reporter.marks                          # another viewer's source
    bus.gui_action_requested.emit(GuiIntent.SHOW_READING_SPOT,
                                  ReadingPositionPayload.spot("/docs/book.pdf", 0, [[10, 10, 50, 20]], scroll=True))
    assert len(reporter.marks) == 1 and jumps == [(0, [[10.0, 10.0, 50.0, 20.0]])]
    reporter.clear_marks()
    assert page.scene() is view.scene and not reporter.marks


@pytest.fixture
def dock():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False))
    pm.list_sources = lambda **_: [{"id": "a", "title": "A.pdf", "path": "/docs/a.pdf"},
                                   {"id": "b", "title": "B.pdf", "path": "/docs/b.pdf"}]
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    pm.db_intelligence.upsert_artifacts([ArtifactRecord(
        artifact_id="e1", artifact_type="entity", exact_text="Maya", status="complete",
        metadata={"entity_type": "UNKNOWN", "mention_count": 3})])
    registry = IntelligenceViewRegistry()
    for spec in builtin_intelligence_views():
        registry.register(spec)
    artifacts = ArtifactService(project_manager=pm)
    ctx = SimpleNamespace(project_manager=pm, artifact_service=artifacts, action_registry=ActionRegistry(),
                          intelligence_view_registry=registry, bus=Bus(),
                          review_summary_service=ReviewSummaryService(artifacts),
                          deterministic_graph_analysis_service=DeterministicGraphAnalysisService(pm, artifacts))
    widget = IntelligenceDockWidget(ctx)
    widget.show()
    wait_for(lambda: widget._refresh_worker is None and widget.scope.count() == 3)
    yield widget
    widget.close()
    wait_for(lambda: widget._refresh_worker is None)


def test_scope_follows_the_opened_source_until_pinned(dock):
    bus, toolbar = dock.ctx.bus, dock.toolbar
    bus.source_switched.emit(None, SimpleNamespace(path="/docs/b.pdf", source_type="pdf"))
    wait_for(lambda: dock.scope.currentData() == "b")
    dock.scope.activated.emit(0)                       # the user picks a scope: pinned
    assert not toolbar.follow.isChecked() and icon_name(toolbar.follow) == "pin"
    bus.source_switched.emit(None, SimpleNamespace(path="/docs/a.pdf", source_type="pdf"))
    QApplication.processEvents()
    assert dock.scope.currentData() == "b"
    toolbar.follow.setChecked(True)                    # following again applies the latest source
    assert dock.scope.currentData() == "a"


def test_review_button_counts_every_queue_for_the_scope(dock):
    toolbar = dock.toolbar
    toolbar.recount()
    wait_for(lambda: toolbar._counts is not None)
    labels = {q["label"] for q in toolbar._counts["queues"]}
    assert "Possible duplicate entities" in labels and "Relation proposals" in labels
    assert toolbar.review.text().startswith("Review")
    toolbar._fill_review_menu()
    texts = [a.text() for a in toolbar.review.menu().actions() if a.text()]
    assert "Review connections between entities…" in texts and "Count again" in texts
