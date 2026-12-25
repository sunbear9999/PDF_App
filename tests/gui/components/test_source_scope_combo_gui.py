"""Source changes refresh an open Intelligence dock without losing selection."""
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from core.events.event_bus import EventBus
from gui.components.source_scope_combo import SourceScopeCombo
from gui.docks.intelligence_dock import IntelligenceDockWidget

APP = QApplication.instance() or QApplication([])


def test_source_selector_preserves_selection_and_cleans_up_bus_subscriptions():
    bus = EventBus()
    combo = SourceScopeCombo(SimpleNamespace(bus=bus))
    changes = []
    combo.sources_invalidated.connect(lambda: changes.append(True))
    combo.set_sources([{"id": "a", "title": "A"}])
    combo.setCurrentIndex(1)
    combo.set_sources([{"id": "b", "title": "B"}, {"id": "a", "title": "Renamed"}])
    assert combo.currentData() == "a" and combo.currentText() == "Renamed"
    bus.source_added.emit(None, None)
    QCoreApplication.processEvents()
    assert len(changes) == 1
    combo.shutdown()
    bus.source_added.emit(None, None)
    QCoreApplication.processEvents()
    assert len(changes) == 1
    combo.set_sources([{"id": "b", "title": "B"}])
    assert combo.currentData() == ""
    combo.deleteLater()


def _wait_for(predicate):
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(5)
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    timer.start()
    deadline.start(5000)
    loop.exec()
    timer.stop()
    deadline.stop()
    assert predicate(), "Intelligence snapshot did not settle"


def test_open_dock_observes_add_rename_and_remove_from_background_snapshots():
    bus = EventBus()
    sources = [{"id": "a", "title": "A"}]
    db = SimpleNamespace(list_artifacts=lambda **_: [], citation_assignments=lambda *_: {},
                         list_stage_runs=lambda **_: [])
    pm = SimpleNamespace(db_intelligence=db, list_sources=lambda **_: list(sources))
    dock = IntelligenceDockWidget(SimpleNamespace(project_manager=pm, bus=bus))
    _wait_for(lambda: dock.scope.count() == 2 and dock._refresh_worker is None)
    dock.scope.setCurrentIndex(1)
    _wait_for(lambda: dock._refresh_worker is None)
    sources.append({"id": "b", "title": "B"})
    bus.source_added.emit(None, None)
    _wait_for(lambda: dock.scope.count() == 3 and dock._refresh_worker is None)
    assert dock.scope.currentData() == "a"
    sources[0]["title"] = "Renamed"
    bus.source_renamed.emit(None, None)
    _wait_for(lambda: dock.scope.currentText() == "Renamed" and dock._refresh_worker is None)
    sources.pop(0)
    bus.source_removed.emit(None, None)
    _wait_for(lambda: dock.scope.count() == 2 and dock._refresh_worker is None)
    assert dock.scope.currentData() == ""
    dock.close()
    dock.deleteLater()


def test_citation_review_labels_show_partial_and_ambiguous_matches():
    from gui.components.intelligence_view_builders import citation_review_text
    assert citation_review_text({"metadata": {"unmatched_numeric_keys": ["99"]}}) == "Missing references: 99"
    assert citation_review_text({"metadata": {"ambiguous": True}}) == "Ambiguous — review assignment"
    assert citation_review_text({"review_state": "corrected", "metadata": {"ambiguous": True}}) == "corrected"
