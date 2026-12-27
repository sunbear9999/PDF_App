from __future__ import annotations

from typing import Any, Callable, Optional

from PySide6.QtCore import QObject

from core.engine.master_runner import MasterActionRunner
from core.events.domains.workflow_events import WorkflowEvent, WorkflowIntent, WorkflowPayload
from core.events.domains.workspace_events import WorkspaceEvent
from core.events.event_bus import EventBus
from core.models.capability_models import CHECKING


class WorkflowNotReady(RuntimeError):
    """The run would fail, because something it needs is not installed. The text says what."""

    def __init__(self, state) -> None:
        super().__init__(state.message)
        self.state = state


class WorkflowRunnerService(QObject):
    """Owns workflow runner creation, queueing, and runner lifecycle events."""

    def __init__(
        self,
        *,
        llm_manager,
        prompt_manager,
        step_manager=None,
        process_registry=None,
        project_manager=None,
        ontology_registry=None,
        blueprint_manager=None,
        node_type_registry=None,
        data_provider_registry=None,
        llm_settings_service=None,
        document_extraction_service=None,
        ranking_feature_service=None,
        pattern_detector_registry=None,
        deterministic_pass_registry=None,
        artifact_service=None,
        hybrid_retrieval_service=None,
        context_packing_service=None,
        model_role_service=None,
        source_intelligence_service=None,
        methodology_service=None,
        event_bus: Optional[EventBus] = None,
        ui_router=None,
        model_provider: Optional[Callable[[], str]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.llm_manager = llm_manager
        self.prompt_manager = prompt_manager
        self.step_manager = step_manager
        self.process_registry = process_registry
        self.project_manager = project_manager
        self.ontology_registry = ontology_registry
        self.blueprint_manager = blueprint_manager
        self.node_type_registry = node_type_registry
        self.data_provider_registry = data_provider_registry
        self.llm_settings_service = llm_settings_service
        self.document_extraction_service = document_extraction_service
        self.ranking_feature_service = ranking_feature_service
        self.pattern_detector_registry = pattern_detector_registry
        self.deterministic_pass_registry = deterministic_pass_registry
        self.artifact_service = artifact_service
        self.hybrid_retrieval_service = hybrid_retrieval_service
        self.context_packing_service = context_packing_service
        self.model_role_service = model_role_service
        self.source_intelligence_service = source_intelligence_service
        self.methodology_service = methodology_service
        self.bus = event_bus or EventBus.get_instance()
        self.ui_router = ui_router
        self.model_provider = model_provider
        self.capability_service = None          # set by PapyrusCore once AI Setup is known
        self._selected_workspace_node_ids: list[str] = []
        self._open_workspace_id = 1
        self.bus.workflow_action_requested.connect(self.handle_intent)
        selection_signal = getattr(self.bus, "workspace_selection_changed", None)
        if selection_signal and hasattr(selection_signal, "connect"):
            selection_signal.connect(self._on_workspace_selection_changed)

    def set_ui_router(self, ui_router):
        self.ui_router = ui_router

    def set_model_provider(self, provider: Callable[[], str]):
        self.model_provider = provider

    def handle_intent(self, intent, payload):
        if isinstance(payload, dict):
            payload = WorkflowPayload(**payload)
        if intent == WorkflowIntent.RUN_BLUEPRINT:
            blueprint = payload.blueprint
            if blueprint is None and payload.blueprint_id:
                registry = getattr(self.blueprint_manager, "registry", None)
                if registry:
                    blueprint = registry.create(
                        payload.blueprint_id,
                        pm=self.prompt_manager,
                        ui_target=payload.target_id or "chat_dock",
                    )
            if blueprint is None:
                raise ValueError(
                    f"Registered workflow blueprint not found: "
                    f"{payload.blueprint_id or '<unspecified>'}"
                )
            try:
                self.run_blueprint(
                    blueprint,
                    payload.initial_state,
                    is_express=payload.is_express,
                    job_name=payload.job_name,
                    job_type=payload.job_type,
                    request_id=payload.job_id,
                    target_id=payload.target_id,
                    blueprint_id=getattr(payload, "blueprint_id", None),
                )
            except WorkflowNotReady as exc:
                self._refuse(exc, blueprint, payload)
        elif intent == WorkflowIntent.ABORT_WORKFLOW:
            if payload.job_id:
                self._abort_requested_workflow(payload.job_id)
            else:
                self._abort_active_workflow()

    def _require_ready(self, blueprint) -> None:
        """The last check before a run, for every route the interface did not already close."""
        if self.capability_service is None:
            return
        state = self.capability_service.for_blueprint(blueprint)
        if not state.available and state.reason != CHECKING:
            raise WorkflowNotReady(state)

    def _refuse(self, error: WorkflowNotReady, blueprint, payload) -> None:
        from core.services.notifications import OPEN_AI_SETUP, NotificationAction, notify
        notify(str(error), "warning", key=f"workflow.not_ready.{error.state.target}", cooldown=5,
               action=NotificationAction("Open AI Setup", OPEN_AI_SETUP, {"target": error.state.target}))
        self.bus.workflow_state_changed.emit(WorkflowEvent.FAILED, WorkflowPayload(
            blueprint=blueprint, job_id=payload.job_id, errors=str(error), target_id=payload.target_id))
        if payload.target_id:                   # the tab that asked shows it and frees its button
            self.bus.ui_render_requested.emit(payload.target_id, {"type": "error", "message": str(error)})

    def run_blueprint(self, blueprint, initial_state: Optional[dict] = None, request_id: Optional[str] = None, **kwargs):
        runner = self.prepare_runner(blueprint, initial_state or {})
        runner.workflow_request_id = request_id
        runner.target_id = kwargs.pop("target_id", None) or getattr(runner, "target_id", None)
        runner.blueprint_id = kwargs.pop("blueprint_id", None) or getattr(runner, "blueprint_id", None)
        if hasattr(runner, "prompt_trace"):
            runner.prompt_trace.target_id = runner.target_id
            runner.prompt_trace.blueprint_id = runner.blueprint_id
        self.start_runner(runner, **kwargs)
        return runner

    def prepare_runner(self, blueprint, initial_state: Optional[dict] = None):
        if blueprint is None:
            raise ValueError("Workflow blueprint is required.")
        self._require_ready(blueprint)
        state = dict(initial_state or {})
        state.setdefault(
            "_selected_workspace_node_ids",
            list(self._selected_workspace_node_ids),
        )
        state.setdefault("_open_workspace_id", self._open_workspace_id)
        if self.model_role_service and getattr(blueprint, "requires_model_setup", True):
            for role_key, state_key in {
                "main_answer_model": "selected_model",
                "fast_worker_model": "fast_worker_model",
                "embedding_model": "embedding_model",
                "reranker_model": "reranker_model",
                "vision_model": "vision_model",
                "transcription_model": "transcription_model",
                "extraction_repair_model": "extraction_repair_model",
            }.items():
                if state_key not in state:
                    try:
                        model = self.model_role_service.resolve_role(role_key)
                        if model:
                            state[state_key] = model
                    except Exception:
                        pass
        if "selected_model" not in state and self.model_provider and getattr(blueprint, "requires_model_setup", True):
            state["selected_model"] = self.model_provider()
        self._prepare_selected_cards(blueprint, state)

        runner = MasterActionRunner(
            blueprint,
            state,
            llm_manager=self.llm_manager,
            prompt_manager=self.prompt_manager,
            step_manager=self.step_manager,
            process_registry=self.process_registry,
            project_manager=self.project_manager,
            ontology_registry=self.ontology_registry,
            blueprint_manager=self.blueprint_manager,
            node_type_registry=self.node_type_registry,
            data_provider_registry=self.data_provider_registry,
            llm_settings_service=self.llm_settings_service,
            document_extraction_service=self.document_extraction_service,
            ranking_feature_service=self.ranking_feature_service,
            pattern_detector_registry=self.pattern_detector_registry,
            deterministic_pass_registry=self.deterministic_pass_registry,
            artifact_service=self.artifact_service,
            hybrid_retrieval_service=self.hybrid_retrieval_service,
            context_packing_service=self.context_packing_service,
            model_role_service=self.model_role_service,
            source_intelligence_service=self.source_intelligence_service,
            methodology_service=self.methodology_service,
        )
        self._attach_runner(runner)
        return runner

    def _prepare_selected_cards(self, blueprint, state: dict) -> None:
        """Size the card text for the answer model, and say so when the option is on but nothing is selected."""
        from core.engine.workflow_context import WorkflowContextResolver, load_global_ai_settings
        if not self.project_manager or not load_global_ai_settings(self.project_manager)["include_selected_nodes"]:
            return
        if "selected_nodes" not in WorkflowContextResolver(self.project_manager).required_contexts(blueprint):
            return
        if not state["_selected_workspace_node_ids"]:
            from core.services.notifications import notify
            notify("No board cards are selected, so none were sent with this message. Select cards in the workspace first.",
                   "info", key="workspace.selected_cards_empty")
            return
        try:
            state.setdefault("_answer_context_tokens", self.model_role_service.max_context_tokens_for_model(
                state.get("selected_model", ""), role="main_answer_model"))
        except Exception:
            pass                                        # the resolver has a default size

    def _on_workspace_selection_changed(self, event, payload):
        if event == WorkspaceEvent.SELECTION_CHANGED:
            selected_ids = (
                payload.get("selected_ids", [])
                if isinstance(payload, dict)
                else getattr(payload, "selected_ids", [])
            )
            workspace_id = (payload.get("workspace_id") if isinstance(payload, dict)
                            else getattr(payload, "workspace_id", None))
            self._open_workspace_id = int(workspace_id or self._open_workspace_id)
            self._selected_workspace_node_ids = list(
                selected_ids or []
            )

    def start_runner(self, runner, is_express: bool = False, job_name: Optional[str] = None, job_type: Optional[str] = None):
        blueprint = getattr(runner, "blueprint", None)
        resolved_job_name = job_name or getattr(blueprint, "name", "AI Action")
        resolved_job_type = job_type or ("Express Tool" if is_express else "Agent")
        self.bus.workflow_state_changed.emit(
            WorkflowEvent.STARTED,
            WorkflowPayload(blueprint=blueprint, initial_state=getattr(runner, "state", {}), job_id=getattr(runner, "workflow_request_id", None), job_name=resolved_job_name, runner=runner),
        )
        if self.process_registry:
            self.process_registry.enqueue_runner(runner, resolved_job_name, resolved_job_type, is_express=is_express)
            job = getattr(runner, "job", None)
            if job:
                job.trace_id = getattr(runner, "trace_id", None)
                job.target_id = getattr(runner, "target_id", None)
                job.blueprint_id = getattr(runner, "blueprint_id", None) or getattr(blueprint, "_registry_id", None)
        else:
            runner.start()
        return runner

    def _persist_prompt_trace(self, runner):
        trace = getattr(runner, "prompt_trace", None)
        if not trace:
            return None
        if not getattr(getattr(runner, "blueprint", None), "requires_model_setup", True) and not trace.calls:
            return None
        # Always save — even with 0 calls — so the Trace button appears and the
        # user can see "run attempted but no LLM step completed" rather than silence.
        trace.trace_id = getattr(runner, "trace_id", None) or trace.trace_id
        trace.job_id = getattr(runner, "workflow_request_id", None) or trace.job_id
        trace.blueprint_id = getattr(runner, "blueprint_id", None) or trace.blueprint_id
        trace.target_id = getattr(runner, "target_id", None) or trace.target_id
        blueprint = getattr(runner, "blueprint", None)
        trace.blueprint_name = getattr(blueprint, "name", trace.blueprint_name)
        pm = self.project_manager
        trace_id = pm.save_prompt_trace(trace) if pm and hasattr(pm, "save_prompt_trace") else None
        if trace_id:
            runner.trace_id = trace_id
            job = getattr(runner, "job", None)
            if job:
                job.trace_id = trace_id
        return trace_id

    def _attach_runner(self, runner):
        runner.finished.connect(self._on_runner_finished)
        if self.ui_router:
            self.ui_router.attach_runner(runner)
        runner.progress_update.connect(
            lambda chunk, r=runner: self.bus.workflow_state_changed.emit(
                WorkflowEvent.PROGRESS,
                WorkflowPayload(blueprint=getattr(r, "blueprint", None), job_id=getattr(r, "workflow_request_id", None), data={"chunk": chunk}, runner=r),
            )
        )
        runner.step_started.connect(
            lambda step_id, r=runner: self.bus.workflow_state_changed.emit(
                WorkflowEvent.PROGRESS,
                WorkflowPayload(blueprint=getattr(r, "blueprint", None), job_id=getattr(r, "workflow_request_id", None), data={"step_id": step_id}, runner=r),
            )
        )
        runner.step_complete.connect(
            lambda step_id, result, snapshot, r=runner: self.bus.workflow_state_changed.emit(
                WorkflowEvent.STEP_COMPLETE,
                WorkflowPayload(blueprint=getattr(r, "blueprint", None), job_id=getattr(r, "workflow_request_id", None), data={"step_id": step_id, "result": result, "state": snapshot}, runner=r),
            )
        )
        runner.state_snapshot.connect(
            lambda step_id, state_json, r=runner: self.bus.workflow_state_changed.emit(
                WorkflowEvent.STATE_SNAPSHOT,
                WorkflowPayload(blueprint=getattr(r, "blueprint", None), job_id=getattr(r, "workflow_request_id", None), data={"step_id": step_id, "state_json": state_json}, runner=r),
            )
        )
        runner.action_complete.connect(
            lambda final_state, r=runner: self._emit_completion(r, final_state)
        )
        runner.error.connect(
            lambda err, r=runner: self._emit_failure(r, err)
        )
        if hasattr(runner, "user_input_requested"):
            runner.user_input_requested.connect(
                lambda step_id, expected, r=runner: self.bus.workflow_state_changed.emit(
                    WorkflowEvent.USER_INPUT_REQUESTED,
                    WorkflowPayload(blueprint=getattr(r, "blueprint", None), job_id=getattr(r, "workflow_request_id", None), data={"step_id": step_id, "expected_inputs": expected}, runner=r),
                )
            )

    def _on_runner_finished(self):
        runner = self.sender()
        job = getattr(runner, "job", None)
        if job and job.abort_event.is_set():
            self.bus.workflow_state_changed.emit(WorkflowEvent.CANCELLED,
                WorkflowPayload(job_id=getattr(runner, "workflow_request_id", None)))

    def _trace_payload_data(self, runner):
        return {
            "trace_id": getattr(runner, "trace_id", None),
            "blueprint_id": getattr(runner, "blueprint_id", None),
            "target_id": getattr(runner, "target_id", None),
        }

    def _emit_completion(self, runner, final_state):
        trace_id = self._persist_prompt_trace(runner)
        data = self._trace_payload_data(runner)
        if trace_id:
            self.bus.ui_render_requested.emit("*", {"type": "prompt_trace_available", **data})
        self.bus.workflow_state_changed.emit(
            WorkflowEvent.COMPLETED,
            WorkflowPayload(
                blueprint=getattr(runner, "blueprint", None),
                job_id=getattr(runner, "workflow_request_id", None),
                initial_state=final_state,
                data=data,
                target_id=getattr(runner, "target_id", None),
                runner=runner,
            ),
        )

    def _emit_failure(self, runner, err):
        trace_id = self._persist_prompt_trace(runner)
        data = self._trace_payload_data(runner)
        if trace_id:
            self.bus.ui_render_requested.emit("*", {"type": "prompt_trace_available", **data})
        self.bus.workflow_state_changed.emit(
            WorkflowEvent.FAILED,
            WorkflowPayload(
                blueprint=getattr(runner, "blueprint", None),
                job_id=getattr(runner, "workflow_request_id", None),
                errors=str(err),
                data=data,
                target_id=getattr(runner, "target_id", None),
                runner=runner,
            ),
        )

    def _abort_active_workflow(self):
        registry = self.process_registry
        job = getattr(registry, "active_job", None) if registry else None
        if job and hasattr(job, "kill"):
            job.kill()

    def _abort_requested_workflow(self, request_id):
        registry = self.process_registry
        if not registry:
            return
        jobs = [getattr(registry, "active_job", None), *registry.pending_queue, *registry.express_jobs]
        for job in jobs:
            if job and getattr(getattr(job, "runner", None), "workflow_request_id", None) == request_id:
                pending = job in registry.pending_queue
                registry.cancel_job(job.id)
                if pending:
                    self.bus.workflow_state_changed.emit(WorkflowEvent.CANCELLED, WorkflowPayload(job_id=request_id))
                return
