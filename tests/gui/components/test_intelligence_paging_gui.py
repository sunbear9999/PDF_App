"""Real QThread dock pages, database search, scoped entities and stale reads."""
import sqlite3
from types import SimpleNamespace

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.registries.intelligence_view_registry import IntelligenceViewRegistry, builtin_intelligence_views
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import DeterministicGraphAnalysisService
from gui.docks.intelligence_dock import IntelligenceDockWidget
from gui.registry.action_spec import ActionRegistry


APP = QApplication.instance() or QApplication([])


def wait_for(predicate):
    loop, poll, timeout = QEventLoop(), QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(5)
    timeout.start(5000)
    loop.exec()
    poll.stop()
    timeout.stop()
    assert predicate(), "The background page did not settle"


def test_dock_pages_searches_whole_scope_and_shows_document_entities():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False))
    pm.list_sources = lambda **_: [{"id": "a", "title": "A.pdf"}, {"id": "b", "title": "B.pdf"}]
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    records = [ArtifactRecord(artifact_id=f"s:{index:04}", source_id="a", artifact_type="sentence",
                             exact_text=f"Sentence {index}") for index in range(1105)]
    records.extend([
        ArtifactRecord(artifact_id="entity", artifact_type="entity", exact_text="Denver", metadata={"entity_type": "LOCATION"}),
        ArtifactRecord(artifact_id="mention:a", source_id="a", artifact_type="entity_mention", parent_artifact_id="entity", exact_text="Denver"),
        ArtifactRecord(artifact_id="mention:b", source_id="b", artifact_type="entity_mention", parent_artifact_id="entity", exact_text="Denver"),
    ])
    pm.db_intelligence.upsert_artifacts(records)
    registry = IntelligenceViewRegistry()
    for spec in builtin_intelligence_views():
        registry.register(spec)
    artifacts = ArtifactService(project_manager=pm)
    actions = ActionRegistry()
    ctx = SimpleNamespace(project_manager=pm, artifact_service=artifacts, action_registry=actions,
                          intelligence_view_registry=registry,
                          deterministic_graph_analysis_service=DeterministicGraphAnalysisService(pm, artifacts))
    dock = IntelligenceDockWidget(ctx)
    try:
        wait_for(lambda: dock._refresh_worker is None)
        index = next(i for i in range(dock.tabs.count()) if dock.tabs.widget(i).property("intelligence_view_id") == "artifacts")
        dock.tabs.setCurrentIndex(index)
        wait_for(lambda: dock._refresh_worker is None)
        tree = dock._rows["artifacts"][0]
        assert tree.topLevelItemCount() == 200 and dock.pager.next.isEnabled()
        first = tree.topLevelItem(0).text(1)
        dock.pager.next.click()
        wait_for(lambda: dock._refresh_worker is None)
        assert tree.topLevelItemCount() == 200 and tree.topLevelItem(0).text(1) != first
        dock.search.setText("Sentence 0")
        wait_for(lambda: not dock.pager.timer.isActive() and dock._refresh_worker is None)
        assert tree.topLevelItemCount() == 1 and tree.topLevelItem(0).text(1) == "Sentence 0"
        dock.search.clear()
        dock.scope.setCurrentIndex(dock.scope.findData("a"))
        entities_index = next(i for i in range(dock.tabs.count()) if dock.tabs.widget(i).property("intelligence_view_id") == "entities")
        dock.tabs.setCurrentIndex(entities_index)
        wait_for(lambda: not dock.pager.timer.isActive() and dock._refresh_worker is None)
        entity_tree = dock._rows["entities"][0]
        assert entity_tree.topLevelItemCount() == 1
        assert entity_tree.topLevelItem(0).childCount() == 1
        assert entity_tree.topLevelItem(0).text(2) == "1 mention · 1 source"
        assert entity_tree.topLevelItem(0).child(0).text(2) == "A.pdf"
    finally:
        dock.close()
        wait_for(lambda: dock._refresh_worker is None)
        dock.deleteLater()
        pm._conn.close()


def test_timeline_projection_and_paging_keep_event_dates_and_hide_citation_dates():
    # The same projector is used by the worker; old artifacts retain the safe
    # citation-aware fallback rather than requiring a model or a new scan.
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = DeterministicGraphAnalysisService(pm, ArtifactService(project_manager=pm))
    rows = [
        {"artifact_id": "event", "artifact_type": "date_mention", "exact_text": "The study began in 2018.", "normalized_text": "2018"},
        {"artifact_id": "citation", "artifact_type": "date_mention", "exact_text": "(Smith, 2018)", "normalized_text": "2018"},
    ]
    assert [item["artifact_id"] for item in service.project_timeline(rows)] == ["event"]
    pm._conn.close()
