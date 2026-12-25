"""Real workers, saved layouts, expanded editing and paged occurrence/history UI."""
import sqlite3
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMainWindow
from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.registries.intelligence_view_registry import IntelligenceViewRegistry, builtin_intelligence_views
from core.events.event_bus import EventBus
from gui.managers.dialog_manager import DialogManager
from gui.docks.intelligence_dock import IntelligenceDockWidget
from gui.components.dialogs.artifact_occurrence_dialog import ArtifactOccurrenceDialog
from gui.components.dialogs.artifact_inspector_dialog import ArtifactInspectorDialog

APP = QApplication.instance() or QApplication([])


def wait_for(predicate):
    loop, poll, deadline = QEventLoop(), QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    poll.start(5)
    deadline.start(5000)
    loop.exec()
    poll.stop()
    deadline.stop()
    assert predicate(), "The background browsing operation did not settle"


@pytest.fixture
def ctx():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False), db_lock=threading.RLock(),
                         _metadata={}, _sources=[{"id": "a", "title": "Research.pdf"}])
    pm.list_sources = lambda **_: pm._sources
    pm.get_metadata = lambda key, default=None: pm._metadata.get(key, default)
    pm.set_metadata = lambda key, value: pm._metadata.__setitem__(key, value)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    registry = IntelligenceViewRegistry()
    for spec in builtin_intelligence_views():
        registry.register(spec)
    window = QMainWindow()
    context = SimpleNamespace(project_manager=pm, artifact_service=service, bus=EventBus(),
                              intelligence_view_registry=registry, dialog_manager=DialogManager(window), window=window)
    yield context
    window.close()
    APP.processEvents()
    pm._conn.close()


def settled(dock):
    return dock._refresh_worker is None and not dock.browser_state.reader.busy and dock.browser_state._loaded


def choose(dock, identity):
    dock.tabs.setCurrentIndex(next(index for index in range(dock.tabs.count())
        if dock.tabs.widget(index).property("intelligence_view_id") == identity))
    wait_for(lambda: settled(dock))


def close_dock(dock):
    dock.close()
    wait_for(lambda: dock._refresh_worker is None and not dock.browser_state.writer.busy)


def test_saved_scope_filter_tab_splitter_and_expansion_restore_after_reopen(ctx):
    ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id="person", artifact_type="entity", exact_text="Alice"))
    ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id="mention", source_id="a", artifact_type="entity_mention", parent_artifact_id="person", exact_text="Alice"))
    dock = IntelligenceDockWidget(ctx)
    dock.resize(950, 850)
    dock.show()
    wait_for(lambda: settled(dock))
    dock.scope.setCurrentIndex(dock.scope.findData("a"))
    choose(dock, "entities")
    dock.search.setText("Alice")
    wait_for(lambda: settled(dock) and not dock.pager.timer.isActive())
    panel = dock._panels["entities"]
    panel.splitter.setSizes([210, 550])
    panel.tree.setExpanded(panel.tree.model().index(0, 0), True)
    panel.tree._sort_page(1)
    dock.browser_state.flush()
    wait_for(lambda: not dock.browser_state.writer.busy)
    sizes = panel.splitter.sizes()
    close_dock(dock)
    reopened = IntelligenceDockWidget(ctx)
    reopened.resize(950, 850)
    reopened.show()
    wait_for(lambda: settled(reopened) and reopened.scope.currentData() == "a")
    assert reopened.tabs.currentWidget().property("intelligence_view_id") == "entities"
    assert reopened.search.text() == "Alice"
    restored = reopened._panels["entities"]
    assert restored.tree.isExpanded(restored.tree.model().index(0, 0))
    assert restored.tree.header().sortIndicatorSection() == 1
    assert abs(restored.splitter.sizes()[0] - sizes[0]) < 15
    reopened._reset_view_layout("entities")
    wait_for(lambda: settled(reopened))
    assert not restored.tree.isSortingEnabled()
    assert not restored.tree.isExpanded(restored.tree.model().index(0, 0))
    close_dock(reopened)


def test_project_switch_clears_cached_rows_and_does_not_copy_view_preferences(ctx):
    ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id="old", source_id="a", artifact_type="sentence", exact_text="Old project passage"))
    dock = IntelligenceDockWidget(ctx)
    wait_for(lambda: settled(dock))
    choose(dock, "artifacts")
    assert dock._rows["artifacts"][0].topLevelItemCount() == 1
    dock.search.setText("Old project")
    wait_for(lambda: settled(dock) and not dock.pager.timer.isActive())
    dock.browser_state.flush()
    wait_for(lambda: not dock.browser_state.writer.busy)
    old_connection = ctx.project_manager._conn
    ctx.bus.project_clearing_started.emit(None, None)
    assert dock._rows["artifacts"][0].topLevelItemCount() == 0
    with ctx.project_manager.db_lock:
        ctx.project_manager._conn = sqlite3.connect(":memory:", check_same_thread=False)
        ctx.project_manager._metadata = {}
        ctx.project_manager._sources = [{"id": "b", "title": "New.pdf"}]
        ctx.project_manager.db_intelligence = IntelligenceDB(ctx.project_manager)
        ctx.project_manager.db_intelligence.init_tables()
    ctx.bus.project_loaded.emit(None, None)
    wait_for(lambda: settled(dock) and dock.scope.findData("b") >= 0)
    assert dock.search.text() == "" and dock.scope.currentData() == ""
    assert dock.tabs.currentWidget().property("intelligence_view_id") == "overview"
    assert ctx.artifact_service.get_browser_preferences()["state"].get("search", "") == ""
    close_dock(dock)
    old_connection.close()


def test_expanded_inspector_uses_shared_editor_and_revision_guard(ctx):
    ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id="s", source_id="a", artifact_type="sentence", exact_text="A useful observation.", metadata={"class_label": "unknown"}))
    dock = IntelligenceDockWidget(ctx)
    wait_for(lambda: settled(dock))
    choose(dock, "artifacts")
    tree = dock._rows["artifacts"][0]
    tree.setCurrentIndex(tree.model().index(0, 0))
    dock._open_inspector("artifacts")
    dialog = ctx.window.findChild(ArtifactInspectorDialog)
    assert dialog is not None
    wait_for(lambda: not dialog.inspector.runner.busy)
    dialog.inspector.form.controls["metadata.class_label"].setCurrentText("evidence")
    dialog.inspector.save()
    wait_for(lambda: not dialog.inspector.runner.busy and settled(dock))
    assert ctx.artifact_service.db.get_artifact("s")["metadata"]["class_label"] == "evidence"
    dialog.inspector.undo()
    wait_for(lambda: not dialog.inspector.runner.busy and settled(dock))
    assert ctx.artifact_service.db.get_artifact("s")["metadata"]["class_label"] == "unknown"
    dialog.close()
    close_dock(dock)


def test_occurrence_dialog_pages_all_mentions_and_searches_beyond_preview(ctx):
    ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id="person", artifact_type="entity", exact_text="Alice"))
    ctx.artifact_service.db.upsert_artifacts([ArtifactRecord(artifact_id=f"mention:{i:03}", source_id="a" if i < 125 else "b",
        artifact_type="entity_mention", parent_artifact_id="person", exact_text=f"Alice mention {i}") for i in range(140)])
    dialog = ArtifactOccurrenceDialog(ctx)
    dialog.configure("person", "a")
    wait_for(lambda: not dialog.runner.busy)
    assert dialog.tree.topLevelItemCount() == 100 and dialog.pager.next.isEnabled()
    dialog.pager.next.click()
    wait_for(lambda: not dialog.runner.busy)
    assert dialog.tree.topLevelItemCount() == 25 and not dialog.pager.next.isEnabled()
    dialog.search.setText("mention 0")
    wait_for(lambda: not dialog.timer.isActive() and not dialog.runner.busy)
    assert dialog.tree.topLevelItemCount() == 1
    dialog.close()
    wait_for(lambda: not dialog.runner.busy)


def test_run_tab_pages_more_than_one_thousand_runs_with_global_search(ctx):
    for index in range(1105):
        ctx.artifact_service.db.record_stage_run(str(index), {"source_id": "a", "stage": "dates", "status": "complete", "model_name": "none"})
    dock = IntelligenceDockWidget(ctx)
    wait_for(lambda: settled(dock))
    choose(dock, "runs")
    assert dock._rows["runs"][0].topLevelItemCount() == 200 and dock.pager.next.isEnabled()
    dock.pager.next.click()
    wait_for(lambda: settled(dock))
    assert dock._rows["runs"][0].topLevelItemCount() == 200
    ctx.artifact_service.db.record_stage_run("unique", {"source_id": "a", "stage": "claims", "status": "failed", "error_text": "Unique failure"})
    dock.search.setText("Unique failure")
    wait_for(lambda: settled(dock) and not dock.pager.timer.isActive())
    assert dock._rows["runs"][0].topLevelItemCount() == 1
    close_dock(dock)


def test_refresh_requests_coalesce_until_finished_delivery_and_keep_latest_query(ctx):
    ctx.artifact_service.db.upsert_artifacts([ArtifactRecord(artifact_id=str(index), source_id="a",
        artifact_type="sentence", exact_text=f"Passage {index}") for index in range(30)])
    dock = IntelligenceDockWidget(ctx)
    wait_for(lambda: settled(dock))
    choose(dock, "artifacts")
    for index in range(25):
        dock.search.setText(f"Passage {index}")
        dock.refresh()
    wait_for(lambda: settled(dock) and not dock.pager.timer.isActive())
    tree = dock._rows["artifacts"][0]
    assert tree.topLevelItemCount() == 1 and tree.topLevelItem(0).text(1) == "Passage 24"
    close_dock(dock)
