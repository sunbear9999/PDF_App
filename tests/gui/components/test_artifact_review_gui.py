"""Real background inline edits, review queue cycling and field help."""
import sqlite3
from types import SimpleNamespace
import threading

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QSplitter

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.help.help_registry import HelpRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.content_loader import load_builtin_topics
from core.events.event_bus import EventBus
from core.events.domains.help_events import HelpIntent
from gui.components.artifact_inspector import ArtifactInspector
from gui.components.artifact_form import show_field_help
from gui.components.artifact_tree import ArtifactTreeView
from gui.components.intelligence_view_builders import populate_citation_tree
from gui.components.dialogs.intelligence_review_dialog import IntelligenceReviewDialog
from gui.components.dialogs.artifact_source_repair import ArtifactSourceRepairDialog
from gui.docks.intelligence_dock import IntelligenceDockWidget
from core.registries.intelligence_view_registry import IntelligenceViewRegistry, builtin_intelligence_views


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
    assert predicate(), "Artifact background task did not settle"


def context():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False), db_lock=threading.RLock(),
                         list_sources=lambda **_: [{"id": "a", "title": "Research.pdf"}],
                         get_metadata=lambda key, default=None: metadata.get(key, default),
                         set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    for identity in ("one", "two"):
        service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="a", artifact_type="sentence",
            exact_text=f"{identity}: The observed results support a useful conclusion.", confidence=0.3,
            metadata={"class_label": "unknown", "argument_eligible": True, "class_scores": {"claim": 0.1}}, model_name="recorded-model"))
    help_registry = HelpRegistry()
    load_builtin_topics(help_registry)
    return SimpleNamespace(project_manager=pm, artifact_service=service, bus=EventBus(),
        intelligence_review_registry=service.review_registry,
        help_service=SimpleNamespace(help_registry=help_registry, ui_target_registry=UITargetRegistry()))


def test_inline_editor_saves_and_undoes_without_modal_or_provenance_controls():
    ctx = context()
    inspector = ArtifactInspector(app_context=ctx)
    inspector.show_record(ctx.artifact_service.db.get_artifact("one"))
    wait_for(lambda: not inspector.runner._workers)
    assert isinstance(inspector.form.controls["metadata.class_label"], QComboBox)
    assert "model_name" not in inspector.form.controls and "locator" not in inspector.form.controls
    inspector.form.controls["metadata.class_label"].setCurrentText("evidence")
    inspector.save()
    wait_for(lambda: not inspector.runner._workers)
    row = ctx.artifact_service.db.get_artifact("one")
    assert row["metadata"]["class_label"] == "evidence" and row["model_name"] == "recorded-model"
    inspector.undo()
    wait_for(lambda: not inspector.runner._workers)
    assert ctx.artifact_service.db.get_artifact("one")["metadata"]["class_label"] == "unknown"
    inspector.shutdown()
    inspector.close()
    inspector.deleteLater()
    ctx.project_manager._conn.close()


def test_review_dialog_cycles_saves_skips_and_resumes():
    ctx = context()
    dialog = IntelligenceReviewDialog(ctx)
    dialog.set_source("a")
    wait_for(lambda: not dialog.runner._workers and dialog.inspector.form is not None)
    first = dialog.inspector.row["artifact_id"]
    dialog.inspector.form.controls["metadata.class_label"].setCurrentText("reasoning")
    dialog.save_next()
    wait_for(lambda: not dialog.runner._workers and not dialog.inspector.runner._workers and dialog.inspector.row.get("artifact_id") != first)
    wait_for(lambda: not dialog.counter._workers and "1 remaining" in dialog.progress.text())   # counted after the item shows
    dialog.skip()
    wait_for(lambda: not dialog.runner._workers and not dialog.inspector.row)
    assert "1 skipped" in dialog.progress.text()
    dialog.close()
    wait_for(lambda: not dialog.runner._workers and not dialog.inspector.runner._workers)
    reopened = IntelligenceReviewDialog(ctx)
    reopened.set_source("a")
    wait_for(lambda: not reopened.runner._workers)
    assert "1 skipped" in reopened.progress.text()
    reopened.undo()
    wait_for(lambda: not reopened.runner._workers and reopened.inspector.row.get("artifact_id") == first)
    assert ctx.artifact_service.db.get_artifact(first)["metadata"]["class_label"] == "unknown"
    reopened.close()
    wait_for(lambda: not reopened.runner._workers)
    ctx.project_manager._conn.close()


def test_field_help_opens_registered_topic_and_source_repair_requires_confirmation():
    ctx = context()
    observed = []
    ctx.bus.help_action_requested.connect(lambda intent, payload: observed.append((intent, payload.topic_id)))
    show_field_help(ctx, "metadata.argument_role")
    assert observed[-1] == (HelpIntent.SHOW_TOPIC, "core.intelligence.field.argument_role")
    assert ctx.help_service.help_registry.get(observed[-1][1]) is not None
    repair = ArtifactSourceRepairDialog(ctx)
    repair.set_record({"locator": {"page": 2, "char_start": 3, "char_end": 50}})
    assert not repair.controls["page"].isEnabled()
    repair.confirmed.setChecked(True)
    assert repair.controls["page"].isEnabled()
    assert set(repair.changes()) == {"locator"}
    repair.close()
    ctx.project_manager._conn.close()


def test_dock_uses_resizable_model_view_inspector():
    ctx = context()
    registry = IntelligenceViewRegistry()
    for spec in builtin_intelligence_views():
        registry.register(spec)
    ctx.intelligence_view_registry = registry
    dock = IntelligenceDockWidget(ctx)
    wait_for(lambda: dock._refresh_worker is None)
    dock.tabs.setCurrentIndex(next(index for index in range(dock.tabs.count())
        if dock.tabs.widget(index).property("intelligence_view_id") == "artifacts"))
    assert dock.findChildren(QSplitter)
    inspector = dock._rows["artifacts"][1]
    assert inspector.maximumHeight() > 245
    assert dock._rows["artifacts"][0].model() is not None
    assert dock._rows["artifacts"][0].topLevelItemCount() == 0
    wait_for(lambda: dock._refresh_worker is None and dock._rows["artifacts"][0].topLevelItemCount() == 2)
    assert "entities" not in dock._rows
    dock.close()
    wait_for(lambda: dock._refresh_worker is None)
    ctx.project_manager._conn.close()


def test_unsaved_edits_are_not_lost_on_refresh_or_selection_change():
    ctx = context()
    inspector = ArtifactInspector(app_context=ctx)
    inspector.show_record(ctx.artifact_service.db.get_artifact("one"))
    wait_for(lambda: not inspector.runner._workers)
    inspector.form.controls["metadata.class_label"].setCurrentText("claim")
    assert inspector.show_record(ctx.artifact_service.db.get_artifact("two")) is False
    assert inspector.row["artifact_id"] == "one"
    assert inspector.form.controls["metadata.class_label"].currentText() == "claim"
    inspector.reset()
    wait_for(lambda: not inspector.runner._workers)
    assert inspector.form.controls["metadata.class_label"].currentText() == "unknown"
    inspector.shutdown()
    inspector.close()
    ctx.project_manager._conn.close()


def test_citation_only_edits_block_switch_skip_and_defer_until_saved():
    ctx = context()
    for identity, kind, text in (("cite", "in_text_citation", "(Example, 2020)"),
                                 ("entry", "citation_entry", "Example (2020). Research.")):
        ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id=identity,
            source_id="a", artifact_type=kind, exact_text=text, confidence=0.3))
    dialog = IntelligenceReviewDialog(ctx)
    dialog.set_source("a")
    wait_for(lambda: not dialog.runner.busy and dialog.inspector.form is not None)
    dialog.queue.setCurrentIndex(dialog.queue.findData("citations"))
    wait_for(lambda: not dialog.runner.busy and dialog.inspector.row.get("artifact_id") == "cite")
    form = dialog.inspector.form
    form.citation_target.setCurrentIndex(form.citation_target.findData("entry"))
    assert form.has_changes and not form.changes()
    dialog.skip()
    assert "Save or discard" in dialog.progress.text()
    dialog.defer()
    assert "Save or discard" in dialog.progress.text()
    dialog.set_source("another-source")
    assert dialog.source_id == "a"
    dialog.queue.setCurrentIndex(dialog.queue.findData("unclassified"))
    assert dialog.queue.currentData() == "citations"
    dialog.save_next()
    wait_for(lambda: not dialog.runner.busy and not dialog.inspector.runner.busy and not dialog.inspector.row)
    assert ctx.artifact_service.db.citation_assignments(artifact_ids=["cite"])["cite"] == "entry"
    dialog.close()
    ctx.project_manager._conn.close()


def test_advanced_record_is_lazy_and_project_close_discards_editor_state():
    ctx = context()
    inspector = ArtifactInspector(app_context=ctx)
    inspector.show_record(ctx.artifact_service.db.get_artifact("one"))
    wait_for(lambda: not inspector.runner.busy)
    assert not inspector.raw.toPlainText()
    inspector.show_raw()
    wait_for(lambda: not inspector.raw_runner.busy)
    assert '"artifact_id": "one"' in inspector.raw.toPlainText()
    inspector.form.controls["metadata.class_label"].setCurrentText("evidence")
    ctx.bus.project_clearing_started.emit(None, None)
    wait_for(lambda: not inspector.raw_runner.busy)
    assert not inspector.row and inspector.form is None and inspector.receipt is None
    inspector.shutdown()
    inspector.shutdown()
    inspector.close()
    ctx.project_manager._conn.close()


def test_model_view_citation_projection_keeps_matched_and_unmatched_children():
    from PySide6.QtCore import Qt
    tree = ArtifactTreeView()
    tree.setHeaderLabels(["Type", "Value", "Source", "State"])
    inspector = ArtifactInspector()
    rows = [{"artifact_id": "entry", "artifact_type": "citation_entry", "exact_text": "Example (2020)"},
            {"artifact_id": "matched", "artifact_type": "in_text_citation", "exact_text": "(Example, 2020)"},
            {"artifact_id": "unmatched", "artifact_type": "in_text_citation", "exact_text": "[99]"}]
    populate_citation_tree(tree, inspector, rows, {"matched": "entry"}, lambda source: "Research.pdf")
    assert tree.topLevelItemCount() == 2
    assert tree.topLevelItem(0).childCount() == 1
    assert tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole)["artifact_id"] == "matched"
    assert tree.topLevelItem(1).child(0).data(0, Qt.ItemDataRole.UserRole)["artifact_id"] == "unmatched"
    inspector.shutdown()
    tree.close()
    inspector.close()


def test_registered_commands_target_visible_owner_and_survive_other_owner_destroy(tmp_path):
    from PySide6.QtWidgets import QWidget
    from PySide6.QtCore import QCoreApplication, QEvent
    from gui.registry.action_spec import ActionRegistry
    from gui.components.artifact_actions import bind_artifact_action
    from gui.managers.keybinding_registry import KeybindingRegistry, KeySpec
    class Owner(QWidget):
        def invoke(self):
            self.calls += 1
    keys = KeybindingRegistry(str(tmp_path))
    keys.register(KeySpec("review.test", "Review", "intelligence", "Test review ownership", ""))
    ctx = SimpleNamespace(action_registry=ActionRegistry(), keybinding_registry=keys)
    first, second = Owner(), Owner()
    first.calls = second.calls = 0
    bind_artifact_action(ctx, first, "review.test", "Review", first.invoke)
    bind_artifact_action(ctx, second, "review.test", "Review", second.invoke)
    assert len(keys._shortcuts["review.test"]) == 2
    first.show()
    ctx.action_registry.get("review.test").callback()
    assert first.calls == 1 and second.calls == 0
    second.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len(keys._shortcuts["review.test"]) == 1
    ctx.action_registry.get("review.test").callback()
    assert first.calls == 2
    first.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert ctx.action_registry.get("review.test") is None
    assert not keys._shortcuts["review.test"]
