"""A running processing request publishes cancellation after cooperative shutdown."""
import threading
import time
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from core.engine.process_manager import ProcessRegistry
from core.events.event_bus import EventBus
from core.events.domains.workflow_events import WorkflowEvent, WorkflowIntent, WorkflowPayload
from core.registries.workflow_registry import build_default_blueprint_node_type_registry
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.services.ai.workflow_runner_service import WorkflowRunnerService


def test_running_request_cancellation_has_terminal_event_and_drains_queue():
    app = QApplication.instance() or QApplication([])
    started = threading.Event()
    def process(_source, **kwargs):
        started.set()
        while not kwargs["cancel_check"]():
            time.sleep(.002)
        return {"status": "cancelled", "results": []}
    bus, registry, events = EventBus(), ProcessRegistry(), []
    service = WorkflowRunnerService(llm_manager=None, prompt_manager=None, process_registry=registry,
        blueprint_manager=SimpleNamespace(registry=build_default_blueprint_registry()),
        node_type_registry=build_default_blueprint_node_type_registry(),
        source_intelligence_service=SimpleNamespace(process_plan=process), event_bus=bus, parent=bus)
    bus.workflow_state_changed.connect(lambda event, payload: events.append((event, payload)))
    bus.workflow_action_requested.emit(WorkflowIntent.RUN_BLUEPRINT, WorkflowPayload(blueprint_id="intelligence_process_source", job_id="active-source",
        initial_state={"source_id": "a", "processing_mode": "missing", "processing_stages": [], "processing_project": []}))
    assert started.wait(2)
    bus.workflow_action_requested.emit(WorkflowIntent.ABORT_WORKFLOW, WorkflowPayload(job_id="active-source"))
    deadline = time.monotonic() + 3
    while (registry.active_job or not any(event == WorkflowEvent.CANCELLED for event, _ in events)) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.002)
    app.processEvents()
    assert registry.active_job is None
    assert any(event == WorkflowEvent.CANCELLED and payload.job_id == "active-source" for event, payload in events)
    assert not any(event == WorkflowEvent.COMPLETED for event, _ in events)
    service.deleteLater()
