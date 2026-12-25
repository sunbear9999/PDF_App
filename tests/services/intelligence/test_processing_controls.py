"""Shared source plans, local commands, project guards and scoped cancellation."""
import sqlite3
from types import SimpleNamespace
from dataclasses import replace
import pytest
from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import StageSpec
from core.models.producer_models import deterministic
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from core.services.intelligence.processing_plan_service import ProcessingPlanService
from core.engine.steps.intelligence_steps import SourceStageStep
from core.engine.blueprints.process_source import get_source_processing_blueprint
from core.registries.blueprint_registry import build_default_blueprint_registry


@pytest.fixture
def plans():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False), list_sources=lambda **_: [{"id": "a", "title": "A.pdf", "source_type": "pdf"}],
        get_metadata=lambda key, default=None: metadata.get(key, default), set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    stages = IntelligenceStageRegistry()
    stages.register(StageSpec("source_registered", label="Source"))
    stages.register(StageSpec("sections", dependencies=["source_registered"], label="Sections"))
    stages.register(StageSpec("dates", dependencies=["source_registered"], label="Dates", model_dependencies=["optional"]))
    policy = ProcessingPolicyService(pm, stage_registry=stages)
    current, calls = set(), []
    def run(source, stage, cancel_check=None):
        calls.append(stage)
        current.add(stage)
        pm.db_intelligence.upsert_stage_status(source, stage, {"status": "complete"})
        return {"stage": stage, "status": "complete"}
    scheduler = SimpleNamespace(is_stage_current=lambda source, stage: stage in current,
        stage_identity=lambda source, stage: deterministic(stage), run_stage_inline=run,
        mark_downstream_stale=lambda *_: None, calls=calls, current=current)
    models = SimpleNamespace(list_dependencies=lambda: [{"id": "optional", "label": "Optional model", "status": "missing", "optional": True, "hardware": "CPU"}])
    service = ProcessingPlanService(policy, stages, scheduler, pm, models)
    service.save_selection("a", {"preset": "manual", "stage_overrides": {"dates": True}})
    yield service
    pm._conn.close()


def test_snapshot_expands_prerequisites_and_keeps_done_unselected_stages_visible(plans):
    data = plans.get_processing_snapshot("a")
    assert data["runnable"] == ["source_registered", "sections", "dates"]
    date = next(row for row in data["items"] if row["stage"] == "dates")
    assert date["dependencies"] == ["sections"] and date["readiness"] == "prerequisites"
    assert "Optional model" in date["readiness_detail"]
    assert data["models"][0]["hardware"] == "CPU"
    plans.process_source("a")
    data = plans.save_selection("a", {"preset": "manual", "stage_overrides": {}})
    assert not data["runnable"]
    assert all(row["status"] == "complete" and not row["selected"] for row in data["items"])


def test_missing_reuses_completed_inputs_and_force_reruns_only_requested_stage(plans):
    assert plans.process_source("a")["status"] == "complete"
    assert plans.scheduler.calls == ["source_registered", "sections", "dates"]
    assert all(row["status"] == "reused" for row in plans.process_source("a")["results"])
    assert plans.process_source("a", "stale")["results"] == []
    plans.process_source("a", "force", ["dates"])
    assert plans.scheduler.calls == ["source_registered", "sections", "dates", "dates"]


def test_invalid_choices_and_foreign_project_do_not_save_or_run(plans):
    with pytest.raises(ValueError):
        plans.save_selection("a", {"preset": "manual", "stage_overrides": {"unknown": True}})
    with pytest.raises(ValueError):
        plans.save_selection("a", {"preset": "manual", "stage_overrides": {"dates": "yes"}})
    with pytest.raises(ValueError, match="Project changed"):
        plans.process_source("a", expected_project=[0, 0])
    assert not plans.scheduler.calls
    assert plans.process_source("a", cancel_check=lambda: True)["status"] == "cancelled"


def test_local_processing_rejects_generative_prerequisites(plans):
    plans.stages.register(StageSpec("generate", resource_class="generative", method_kind="generative"))
    plans.stages.register(StageSpec("consumer", dependencies=["generate"]))
    with pytest.raises(ValueError, match="local stages"):
        plans.process_source("a", "selected", ["consumer"])
    assert not plans.scheduler.calls


def test_registered_blueprint_uses_shared_source_step_without_model_setup():
    blueprint = build_default_blueprint_registry().create("intelligence_process_source")
    assert not blueprint.requires_model_setup
    assert [step.step_type for step in blueprint.steps] == ["SOURCE_STAGE"]
    assert blueprint.mount_points == ["intelligence_processing"]


def test_source_step_dispatches_same_plan_and_returns_errors_as_execution_results(plans):
    service = SimpleNamespace(process_plan=plans.process_source)
    context = SimpleNamespace(source_intelligence_service=service, is_aborted=lambda: False)
    result = SourceStageStep().execute(context, {"action": "process_plan", "source_id": "a", "mode": "missing"})
    assert result.state_updates["source_processing_result"]["status"] == "complete"
    result = SourceStageStep().execute(context, {"action": "process_plan", "source_id": "a", "mode": "invalid"})
    assert result.raw_value["status"] == "failed" and result.raw_value["error"]


def test_live_model_role_readiness_and_media_segments(plans):
    plans.stages.register(StageSpec("vector", model_role="embedding_model"))
    plans.roles = SimpleNamespace(describe_role=lambda _: {"available": True, "capability_ok": True}, llm_manager=SimpleNamespace(ai_enabled=False))
    row = next(row for row in plans.processing_snapshot("a")["items"] if row["stage"] == "vector")
    assert row["readiness"] == "blocked_model"
    plans.roles.llm_manager.ai_enabled = True
    row = next(row for row in plans.processing_snapshot("a")["items"] if row["stage"] == "vector")
    assert row["readiness"] == "ready"
    plans.project_manager.list_sources = lambda **_: [{"id": "a", "source_type": "audio"}]
    plans.stages.register(StageSpec("media", source_categories=["audio"]))
    plans.scheduler.has_source_transcript = lambda _: False
    row = next(row for row in plans.processing_snapshot("a")["items"] if row["stage"] == "media")
    assert row["readiness"] == "blocked_input"
    plans.scheduler.has_source_transcript = lambda _: True
    assert next(row for row in plans.processing_snapshot("a")["items"] if row["stage"] == "media")["readiness"] == "ready"


def test_project_switch_between_stages_stops_without_writing_new_ledger(plans):
    old_run = plans.scheduler.run_stage_inline
    def switch_project(source, stage, cancel_check=None):
        result = old_run(source, stage, cancel_check)
        plans.project_manager.db_intelligence = None
        return result
    plans.scheduler.run_stage_inline = switch_project
    assert plans.process_source("a")["status"] == "cancelled"
    assert plans.scheduler.calls == ["source_registered"]


def test_workflow_runner_executes_source_command_in_queue_without_model_discovery(plans):
    import time
    import threading
    from unittest.mock import Mock
    from PySide6.QtWidgets import QApplication
    from core.events.event_bus import EventBus
    from core.events.domains.workflow_events import WorkflowIntent, WorkflowEvent, WorkflowPayload
    from core.engine.process_manager import ProcessRegistry
    from core.registries.workflow_registry import build_default_blueprint_node_type_registry
    from core.services.ai.workflow_runner_service import WorkflowRunnerService
    app = QApplication.instance() or QApplication([])
    bus, registry = EventBus(), ProcessRegistry()
    observed, threads = [], []
    def process(source_id, **kwargs):
        threads.append(threading.get_ident())
        return plans.process_source(source_id, **kwargs)
    role, model = Mock(), Mock()
    service = WorkflowRunnerService(llm_manager=SimpleNamespace(collection=None), prompt_manager=None,
        process_registry=registry, project_manager=plans.project_manager, model_role_service=role, model_provider=model,
        node_type_registry=build_default_blueprint_node_type_registry(),
        blueprint_manager=SimpleNamespace(registry=build_default_blueprint_registry()),
        source_intelligence_service=SimpleNamespace(process_plan=process), event_bus=bus, parent=bus)
    bus.workflow_state_changed.connect(lambda event, payload: observed.append((event, payload)))
    bus.workflow_action_requested.emit(WorkflowIntent.RUN_BLUEPRINT, WorkflowPayload(blueprint_id="intelligence_process_source", job_id="run-a",
        initial_state={"source_id": "a", "processing_mode": "missing", "processing_stages": [], "processing_project": plans.processing_snapshot("a")["project_identity"]}))
    deadline = time.monotonic() + 3
    while (registry.active_job or not any(event == WorkflowEvent.COMPLETED for event, _ in observed)) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.002)
    app.processEvents()
    completed = [payload for event, payload in observed if event == WorkflowEvent.COMPLETED]
    assert completed and completed[0].job_id == "run-a"
    assert completed[0].initial_state["source_processing_result"]["status"] == "complete"
    assert threads and threads[0] != threading.get_ident()
    role.resolve_role.assert_not_called()
    model.assert_not_called()
    assert registry.active_job is None
    service.deleteLater()


def test_scoped_cancel_leaves_unrelated_active_job_running():
    from core.engine.process_manager import ProcessRegistry, LLMJob
    from core.events.event_bus import EventBus
    from core.events.domains.workflow_events import WorkflowIntent, WorkflowEvent, WorkflowPayload
    from core.services.ai.workflow_runner_service import WorkflowRunnerService
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    bus, registry = EventBus(), ProcessRegistry()
    active = LLMJob("unrelated", SimpleNamespace(workflow_request_id="other"))
    queued = LLMJob("source", SimpleNamespace(workflow_request_id="source"))
    registry.active_job, registry.pending_queue = active, [queued]
    events = []
    bus.workflow_state_changed.connect(lambda event, payload: events.append((event, payload)))
    service = WorkflowRunnerService(llm_manager=None, prompt_manager=None, event_bus=bus, process_registry=registry, parent=bus)
    service.handle_intent(WorkflowIntent.ABORT_WORKFLOW, WorkflowPayload(job_id="source"))
    assert not active.abort_event.is_set() and queued.abort_event.is_set()
    assert not registry.pending_queue
    assert events[0][0] == WorkflowEvent.CANCELLED and events[0][1].job_id == "source"
    service.deleteLater()
