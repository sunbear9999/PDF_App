"""Source plan drafts, live source lists, scoped workflow commands and model ownership."""
import sqlite3
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QEvent

from core.db.intelligence_db import IntelligenceDB
from core.events.event_bus import EventBus
from core.events.domains.workflow_events import WorkflowIntent, WorkflowEvent, WorkflowPayload
from core.help.ui_target_registry import UITargetRegistry
from core.models.intelligence_models import StageSpec
from core.models.producer_models import deterministic
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from core.services.intelligence.processing_plan_service import ProcessingPlanService
from gui.components.dialogs.source_processing_dialog import SourceProcessingDialog
from core.services.intelligence.model_install_service import ModelInstallService
from core.services.system.install_manager import InstallManager
from gui.components.model_dependency_card import ModelDependencyCard

APP = QApplication.instance() or QApplication([])


def until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(.002)
    APP.processEvents()
    assert predicate()


@pytest.fixture
def context():
    metadata, sources = {}, [{"id": "a", "title": "A.pdf", "source_type": "pdf"}]
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False),
        list_sources=lambda **_: list(sources), get_metadata=lambda key, default=None: metadata.get(key, default),
        set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    stages = IntelligenceStageRegistry()
    stages.register(StageSpec("source_registered", label="Source registry", description="Record a source"))
    stages.register(StageSpec("sections", label="Sections", dependencies=["source_registered"]))
    policy = ProcessingPolicyService(pm, stage_registry=stages)
    policy.set_source_selection("a", {"preset": "manual", "stage_overrides": {"sections": True}})
    scheduler = SimpleNamespace(is_stage_current=lambda *_: False, stage_identity=lambda _, key: deterministic(key))
    ctx = SimpleNamespace(bus=EventBus(), sources=sources, processing_plan_service=ProcessingPlanService(policy, stages, scheduler, pm),
        help_service=SimpleNamespace(ui_target_registry=UITargetRegistry()))
    yield ctx
    APP.processEvents()
    pm._conn.close()


def open_dialog(context):
    dialog = SourceProcessingDialog(context)
    dialog.show()
    dialog.set_source("a")
    until(lambda: dialog.data.get("source_id") == "a" and not dialog.reader.busy)
    return dialog


def close_dialog(dialog):
    dialog.close()
    until(lambda: not dialog.reader.busy)
    dialog.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    APP.processEvents()


def test_draft_preview_save_discard_live_sources_and_help_cleanup(context):
    dialog = open_dialog(context)
    try:
        assert dialog.table.rows["source_registered"]["reason"].startswith("required by")
        target = context.help_service.ui_target_registry.resolve_nearest_ancestor(dialog.preset)
        assert context.help_service.ui_target_registry.get_topic_id(target) == "core.intelligence.processing_methods"
        dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        until(lambda: dialog._dirty and not dialog.table.rows["sections"]["selected"])
        assert not dialog.buttons["run_missing"].isEnabled()
        dialog.save_plan()
        until(lambda: not dialog._dirty and not dialog.reader.busy)
        assert context.processing_plan_service.policy.selection_for_source(context.sources[0]).stage_overrides == {"sections": False}
        dialog._choice("sections", True)
        dialog.discard_plan()
        until(lambda: not dialog.reader.busy and not dialog.table.rows["sections"]["selected"])
        context.sources.append({"id": "b", "title": "B.pdf", "source_type": "pdf"})
        context.bus.source_added.emit(None, None)
        until(lambda: dialog.scope.findData("b") >= 0)
        assert dialog.scope.currentData() == "a"
        context.sources.pop(0)
        context.bus.source_removed.emit(None, None)
        until(lambda: dialog.scope.findData("a") < 0 and not dialog.reader.busy)
        assert not dialog.data.get("source_id") and not dialog.table.rows
    finally:
        close_dialog(dialog)
    assert context.help_service.ui_target_registry.resolve(target) is None


def test_force_command_scoped_cancel_and_failure_summary(context):
    requests = []
    context.bus.workflow_action_requested.connect(lambda event, payload: requests.append((event, payload)))
    dialog = open_dialog(context)
    try:
        dialog.table.setCurrentCell(1, 1)
        dialog.force_selected()
        intent, request = requests[-1]
        assert intent == WorkflowIntent.RUN_BLUEPRINT and request.blueprint_id == "intelligence_process_source"
        assert request.initial_state["processing_stages"] == ["sections"]
        assert request.initial_state["processing_mode"] == "force"
        assert request.initial_state["processing_project"] == dialog.data["project_identity"]
        context.bus.workflow_state_changed.emit(WorkflowEvent.COMPLETED, WorkflowPayload(job_id="other"))
        APP.processEvents()
        assert dialog._job == request.job_id
        dialog.cancel()
        assert requests[-1][0] == WorkflowIntent.ABORT_WORKFLOW and requests[-1][1].job_id == request.job_id
        context.bus.workflow_state_changed.emit(WorkflowEvent.COMPLETED, WorkflowPayload(job_id=request.job_id,
            initial_state={"source_processing_result": {"status": "partial", "results": [{"status": "failed"}, {"status": "blocked"}]}}))
        until(lambda: not dialog._job and "1 failed" in dialog.status.text())
        assert "1 blocked" in dialog.status.text()
    finally:
        close_dialog(dialog)


def test_project_close_cancels_own_request_and_discards_late_snapshots(context):
    requests = []
    context.bus.workflow_action_requested.connect(lambda event, payload: requests.append((event, payload)))
    dialog = open_dialog(context)
    dialog.run_missing()
    job_id = dialog._job
    context.bus.project_clearing_started.emit(None, None)
    until(lambda: dialog._closing and not dialog.reader.busy)
    assert requests[-1][0] == WorkflowIntent.ABORT_WORKFLOW and requests[-1][1].job_id == job_id
    assert not dialog.isVisible()
    dialog.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    APP.processEvents()


def _install_services(context, operation):
    models = SimpleNamespace(perform_operation=operation, get=lambda _id: None)
    context.install_manager = InstallManager()
    context.model_install_service = ModelInstallService(context.install_manager, models, context.bus)


def test_installation_runs_off_thread_and_survives_a_closed_card(context):
    started, ended = threading.Event(), threading.Event()
    thread_ids = []
    def operation(dep_id, **kwargs):
        thread_ids.append(threading.get_ident())
        started.set()
        while not kwargs["cancel_check"]():
            time.sleep(.002)
        ended.set()
        return {"ok": False, "error": "Canceled"}
    _install_services(context, operation)
    card = ModelDependencyCard(context)
    card.set_dependency({"id": "test", "kind": "onnx_hf", "label": "Example", "installable": True})
    changes = Mock()
    card.changed.connect(changes)
    card.install()
    until(started.is_set)
    assert thread_ids[0] != threading.get_ident()
    assert card.install_button.text() == "Cancel"
    card.shutdown()
    assert not ended.is_set() and context.model_install_service.job("test").active
    again = ModelDependencyCard(context)                                    # the window is opened again
    again.set_dependency({"id": "test", "kind": "onnx_hf", "label": "Example", "installable": True})
    assert again.install_button.text() == "Cancel"
    again.install()
    until(lambda: ended.is_set() and not context.install_manager.busy())
    assert again.status.text() == "Canceled" and again.install_button.text() == "Install / repair"
    changes.assert_not_called()
    again.shutdown()
    again.deleteLater()
    card.deleteLater()
    APP.processEvents()


@pytest.mark.parametrize("action", ["import", "validate"])
def test_model_import_and_validation_use_same_worker(context, action):
    calls = []
    def operation(dep_id, **kwargs):
        calls.append((dep_id, kwargs["action"], kwargs["source_dir"], threading.get_ident()))
        return {"ok": True}
    _install_services(context, operation)
    card = ModelDependencyCard(context)
    card.set_dependency({"id": "test", "kind": "manual", "label": "Custom classifier"})
    card._start(action, "/tmp/package")
    until(lambda: calls and not context.install_manager.busy())
    assert calls[0][:3] == ("test", action, "/tmp/package")
    assert calls[0][3] != threading.get_ident()
    assert card.validate_button.isEnabled()
    card.shutdown()
    card.deleteLater()
    APP.processEvents()


def test_optional_resource_card_switches_its_project_setting(context):
    state, threads = {}, []

    def enabled(setting_key):
        threads.append(threading.get_ident())
        return state.get(setting_key, False)

    def set_enabled(setting_key, enabled):
        threads.append(threading.get_ident())
        state[setting_key] = enabled
        return enabled

    context.model_readiness_service = SimpleNamespace(
        resource_enabled=enabled, set_resource_enabled=set_enabled, project_manager=None, db=None,
        allow_without_project=True, manages_project_locks=True)
    card = ModelDependencyCard(context)
    card.set_dependency({"id": "geonames_gazetteer", "kind": "dataset", "label": "Gazetteer", "status": "missing",
                         "setting_key": "use_gazetteer"})
    until(lambda: threads)
    assert not card.use_box.isHidden() and not card.use_box.isEnabled()   # install first
    card.set_dependency({**card.dependency, "status": "ready"})
    until(card.use_box.isEnabled)
    changes = Mock()
    card.changed.connect(changes)
    card.use_box.setChecked(True)
    until(lambda: changes.called)
    assert state == {"use_gazetteer": True} and card.use_box.isChecked()
    assert threading.get_ident() not in threads                            # never in a Qt slot
    card.set_dependency({"id": "nli", "kind": "onnx_hf", "label": "NLI", "status": "ready"})
    assert card.use_box.isHidden()
    card.deleteLater()
    APP.processEvents()
