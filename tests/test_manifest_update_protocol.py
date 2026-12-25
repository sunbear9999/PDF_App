import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.engine.action_model import ActionStep, AIActionBlueprint
from core.engine.default_blueprints import DefaultBlueprints
from core.engine.master_runner import MasterActionRunner
from core.engine.process_manager import ProcessRegistry
from core.engine.steps.llm_query_step import LLMQueryStep
from core.engine.steps.dispatch_event_step import DispatchEventStep
from core.engine.ui_router import BlueprintUIRouter
from core.events.domains.workflow_events import WorkflowIntent, WorkflowPayload
from core.models.prompt_models import collect_step_prompt_usage
from core.plugins.plugin_step_protocol import StepContext
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.registries.workflow_registry import build_default_blueprint_node_type_registry
from core.services.ai.workflow_runner_service import WorkflowRunnerService


APP = QApplication.instance() or QApplication([])


class _Target:
    def __init__(self):
        self.payloads = []

    def receive_ai_payload(self, payload):
        self.payloads.append(dict(payload))


class _ProjectManager:
    def __init__(self, manifest='{"Existing": "kept"}'):
        self.manifest = manifest
        self.saved_messages = []

    def get_metadata(self, key, default=None):
        return self.manifest if key == "project_manifest" else default

    def set_metadata(self, key, value):
        assert key == "project_manifest"
        self.manifest = value

    def save_chat_message(self, *args):
        self.saved_messages.append(args)


def _saved_structured_step(ui_target="chat_dock"):
    """The JSON step of earlier versions, which saved custom blueprints still contain."""
    return ActionStep(
        step_id="update_project_manifest", step_type="LLM_QUERY",
        inputs={"query": "{prompt:Manifest Structured Update Query}\n\nUSER REQUEST:\n{user_query}"},
        prompt_key="General Assistant", model="{fast_worker_model}", model_role="fast_worker_model",
        required_context=["manifest"], allow_manifest_updates=True, manifest_update_protocol="structured",
        output_schema_prompt_key="Manifest Structured JSON Enforcer", llm_retry_attempts=1,
        output_schema={"action": "update | no_change", "changes": {}, "reason": ""},
        llm_options={"temperature": 0.1, "json_mode": True, "num_predict": 1600, "num_ctx": 32768},
        output_key="manifest_update_result", ui_format="silent", ui_target=ui_target)


def _router_for(step, project_manager=None):
    project_manager = project_manager or _ProjectManager()
    target = _Target()
    runner = SimpleNamespace(
        blueprint=AIActionBlueprint("test", "", steps=[step]),
        resolved_step_specs={step.step_id: step},
        current_executing_step=step,
        trace_id="trace-manifest",
        blueprint_id="test",
    )
    router = BlueprintUIRouter(project_manager=project_manager)
    router.register_target("chat_dock", target)
    router._get_runner = lambda: runner
    return router, target, project_manager


def test_structured_manifest_update_reports_attempt_and_persists_success():
    step = _saved_structured_step()
    router, target, project_manager = _router_for(step)

    router._handle_step_started(step.step_id)
    router._handle_step_complete(
        step.step_id,
        json.dumps({
            "action": "update",
            "changes": {"Core Thesis": "A refined thesis"},
            "reason": "The brainstorm refined the thesis.",
        }),
        "{}",
    )

    statuses = [payload for payload in target.payloads if payload["type"].startswith("manifest_")]
    assert statuses[0]["status"] == "attempted"
    assert statuses[1]["status"] == "succeeded"
    assert statuses[1]["successful"] is True
    assert json.loads(project_manager.manifest) == {
        "Existing": "kept",
        "Core Thesis": "A refined thesis",
    }
    assert len(project_manager.saved_messages) == 1


def test_invalid_manifest_response_is_visible_and_does_not_mutate_state():
    step = _saved_structured_step()
    router, target, project_manager = _router_for(step)

    router._handle_step_started(step.step_id)
    router._handle_step_complete(
        step.step_id,
        "<output>No further action is required.</output>",
        "{}",
    )

    result = next(
        payload for payload in target.payloads
        if payload.get("type") == "manifest_update_status" and payload.get("status") != "attempted"
    )
    assert result["status"] == "failed"
    assert result["successful"] is False
    assert json.loads(project_manager.manifest) == {"Existing": "kept"}
    assert len(project_manager.saved_messages) == 1


def test_manifest_execution_error_reports_specific_failed_attempt():
    step = _saved_structured_step()
    router, target, project_manager = _router_for(step)

    router._handle_step_started(step.step_id)
    router._handle_error("Model connection failed")

    statuses = [
        payload for payload in target.payloads
        if payload.get("type") == "manifest_update_status"
    ]
    assert [payload["status"] for payload in statuses] == ["attempted", "failed"]
    assert statuses[-1]["successful"] is False
    assert not any(payload.get("type") == "error" for payload in target.payloads)
    assert len(project_manager.saved_messages) == 1


def test_structured_no_change_is_reported_as_successful_check():
    step = _saved_structured_step()
    router, target, project_manager = _router_for(step)

    router._handle_step_complete(
        step.step_id,
        '{"action":"no_change","changes":{},"reason":"Only formatting changed."}',
        "{}",
    )

    result = next(payload for payload in target.payloads if payload.get("type") == "manifest_update_status")
    assert result["status"] == "skipped"
    assert result["successful"] is True
    assert json.loads(project_manager.manifest) == {"Existing": "kept"}


def test_full_manifest_document_is_accepted_without_response_envelope():
    step = _saved_structured_step()
    router, target, project_manager = _router_for(step)
    full_manifest = {
        "manifest_version": "1.0",
        "title": "Integrated Framework for Existential and Empirical Inquiry",
        "goal": "Synthesize empirical observation with philosophical inquiry.",
        "Major Topics": {"Reincarnation": ["Neuroscience", "Metaphysics"]},
    }

    router._handle_step_complete(step.step_id, json.dumps(full_manifest), "{}")

    result = next(payload for payload in target.payloads if payload.get("type") == "manifest_updated")
    assert result["status"] == "succeeded"
    saved = json.loads(project_manager.manifest)
    assert saved["title"] == full_manifest["title"]
    assert saved["Major Topics"] == full_manifest["Major Topics"]


def test_legacy_custom_manifest_step_keeps_tag_protocol_support():
    step = ActionStep(
        step_id="plugin_manifest_update",
        step_type="LLM_QUERY",
        allow_manifest_updates=True,
        ui_format="silent",
        ui_target="chat_dock",
    )
    router, target, project_manager = _router_for(step)

    router._handle_step_complete(
        step.step_id,
        '<UPDATE_MANIFEST>{"Open Questions":["What next?"]}</UPDATE_MANIFEST>',
        "{}",
    )

    assert any(payload.get("status") == "succeeded" for payload in target.payloads)
    assert json.loads(project_manager.manifest)["Open Questions"] == ["What next?"]


class _LLM:
    def __init__(self):
        self.kwargs = None

    def query(self, **kwargs):
        self.kwargs = kwargs
        return json.dumps({
            "final_output": {
                "action": "update",
                "changes": {"Core Thesis": "Refined"},
                "reason": "New content",
            }
        })


class _Prompts:
    def __init__(self):
        self.requested = []

    def get_prompt(self, key):
        self.requested.append(key)
        return {
            "General Assistant": "General system.",
            "Manifest Structured Update Directive": "STRUCTURED MANIFEST CONTRACT",
            "Manifest Structured JSON Enforcer": "DIRECT JSON: {schema_str}",
            "Context Inject - Manifest": "MANIFEST: {project_manifest}",
            "JSON Schema Enforcer": "SCHEMA: {schema_str}",
        }.get(key, "")


def test_saved_structured_manifest_step_keeps_its_prompt_contract():
    step = _saved_structured_step()
    llm = _LLM()
    prompts = _Prompts()
    context = StepContext(
        llm_manager=llm,
        prompt_manager=prompts,
        state={
            "selected_model": "test-model",
            "include_manifest": True,
            "allow_manifest_updates": True,
            "project_manifest": "{}",
        },
    )
    context._step_proxy = step

    result = LLMQueryStep().execute(
        context,
        {"query": "Update from this brainstorm", "_resolved_model": "test-model"},
    )

    assert step.manifest_update_protocol == "structured"
    assert step.output_schema
    assert "Manifest Structured Update Directive" in prompts.requested
    assert "Manifest Structured JSON Enforcer" in prompts.requested
    assert "JSON Schema Enforcer" not in prompts.requested
    assert "Manifest Update Directive" not in prompts.requested
    assert json.loads(result.raw_value)["action"] == "update"
    assert any(event.event_type == "prompt_trace" for event in result.system_events)
    usage = collect_step_prompt_usage(step)
    assert "Manifest Structured Update Query" in usage.explicit
    assert "Manifest Structured Update Directive" in usage.implicit


def test_manifest_dispatch_resolves_answer_and_uses_registered_job_payload():
    dispatch = DefaultBlueprints.get_manifest_update_dispatch_step()
    context = StepContext(
        prompt_manager=_Prompts(),
        state={
            "user_query": "What does Tihō mean?",
            "final_answer": "Tihō is described in the source.",
        },
    )

    result = DispatchEventStep().execute(context, dispatch.inputs)
    event = result.system_events[0]
    payload = event.payload["payload"]

    assert event.payload["intent"] == WorkflowIntent.RUN_BLUEPRINT
    assert payload.blueprint_id == "project_manifest_update"
    assert payload.initial_state["manifest_user_query"] == "What does Tihō mean?"
    assert payload.initial_state["manifest_answer"] == "Tihō is described in the source."
    assert payload.initial_state["allow_manifest_updates"] is True


def test_registered_manifest_job_resolves_without_embedding_a_blueprint():
    class _Signal:
        def connect(self, _slot):
            return None

    service = WorkflowRunnerService(
        llm_manager=None,
        prompt_manager=None,
        blueprint_manager=SimpleNamespace(
            registry=build_default_blueprint_registry()
        ),
        event_bus=SimpleNamespace(workflow_action_requested=_Signal()),
    )
    calls = []
    service.run_blueprint = lambda blueprint, state, **kwargs: calls.append(
        (blueprint, state, kwargs)
    )

    service.handle_intent(
        WorkflowIntent.RUN_BLUEPRINT,
        WorkflowPayload(
            blueprint_id="project_manifest_update",
            target_id="brainstorm_dock",
            initial_state={
                "manifest_user_query": "Develop the idea",
                "manifest_answer": "A durable conclusion",
                "allow_manifest_updates": True,
            },
        ),
    )

    blueprint, state, kwargs = calls[0]
    assert blueprint.name == "Project Manifest Update"
    assert [step.step_id for step in blueprint.steps] == ["prepare_manifest_update", "update_project_manifest"]
    write = blueprint.steps[1]
    assert write.ui_target == "brainstorm_dock"
    assert write.model_role == "main_answer_model" and write.manifest_update_protocol == "lines"
    assert write.llm_options["num_predict"] == 500 and write.llm_options["think"] is False
    assert state["manifest_answer"] == "A durable conclusion"
    assert kwargs["blueprint_id"] == "project_manifest_update"


def test_manifest_step_retries_one_transient_transport_failure():
    class _FlakyLLM(_LLM):
        def __init__(self):
            super().__init__()
            self.call_count = 0

        def query(self, **kwargs):
            self.call_count += 1
            if self.call_count == 1:
                return "[Generation Error: ('Connection aborted.', RemoteDisconnected())]"
            return super().query(**kwargs)

    step = _saved_structured_step()
    llm = _FlakyLLM()
    prompts = _Prompts()
    context = StepContext(
        llm_manager=llm,
        prompt_manager=prompts,
        state={
            "selected_model": "test-model",
            "include_manifest": True,
            "allow_manifest_updates": True,
            "project_manifest": "{}",
        },
    )
    context._step_proxy = step

    result = LLMQueryStep().execute(
        context,
        {"query": "Update from this brainstorm", "_resolved_model": "test-model"},
    )

    assert step.llm_retry_attempts == 1
    assert llm.call_count == 2
    assert json.loads(result.raw_value)["action"] == "update"


def test_exhausted_manifest_transport_error_becomes_visible_nonfatal_result():
    class _DisconnectedLLM(_LLM):
        def __init__(self):
            super().__init__()
            self.call_count = 0

        def query(self, **kwargs):
            self.call_count += 1
            return "[Generation Error: ('Connection aborted.', RemoteDisconnected())]"

    step = _saved_structured_step()
    llm = _DisconnectedLLM()
    context = StepContext(
        llm_manager=llm,
        prompt_manager=_Prompts(),
        state={
            "selected_model": "test-model",
            "include_manifest": True,
            "allow_manifest_updates": True,
            "project_manifest": "{}",
        },
    )
    context._step_proxy = step

    result = LLMQueryStep().execute(
        context,
        {"query": "Update from this brainstorm", "_resolved_model": "test-model"},
    )
    status, changes, detail = BlueprintUIRouter._parse_manifest_result(
        step,
        result.raw_value,
    )

    assert llm.call_count == 2
    assert status == "failed"
    assert changes == {}
    assert "connection failed" in detail


def test_raised_manifest_transport_error_is_also_nonfatal_after_retry():
    class _RaisingLLM(_LLM):
        def __init__(self):
            super().__init__()
            self.call_count = 0

        def query(self, **kwargs):
            self.call_count += 1
            raise ConnectionError("RemoteDisconnected")

    step = _saved_structured_step()
    llm = _RaisingLLM()
    context = StepContext(
        llm_manager=llm,
        prompt_manager=_Prompts(),
        state={
            "selected_model": "test-model",
            "include_manifest": True,
            "allow_manifest_updates": True,
            "project_manifest": "{}",
        },
    )
    context._step_proxy = step

    result = LLMQueryStep().execute(
        context,
        {"query": "Update from this brainstorm", "_resolved_model": "test-model"},
    )

    assert llm.call_count == 2
    assert "[Generation Error: RemoteDisconnected]" == result.raw_value


def test_threaded_runner_delivers_manifest_completion_before_registry_cleanup():
    step = _saved_structured_step(ui_target="brainstorm_dock")
    blueprint = AIActionBlueprint(
        name="threaded-manifest",
        description="",
        steps=[step],
    )
    project_manager = _ProjectManager()
    process_registry = ProcessRegistry()
    target = _Target()
    router = BlueprintUIRouter(
        process_registry=process_registry,
        project_manager=project_manager,
    )
    router.register_target("brainstorm_dock", target)
    runner = MasterActionRunner(
        blueprint,
        {
            "selected_model": "test-model",
            "include_manifest": True,
            "allow_manifest_updates": True,
            "project_manifest": project_manager.manifest,
        },
        llm_manager=_LLM(),
        prompt_manager=_Prompts(),
        process_registry=process_registry,
        project_manager=project_manager,
        node_type_registry=build_default_blueprint_node_type_registry(),
    )
    runner.target_id = "brainstorm_dock"
    router.attach_runner(runner)

    process_registry.enqueue_runner(runner, "Manifest Update")
    assert runner.wait(5000)
    for _ in range(10):
        APP.processEvents()

    statuses = [
        payload.get("status") for payload in target.payloads
        if payload.get("type") in {"manifest_update_status", "manifest_updated"}
    ]
    assert statuses == ["attempted", "succeeded"]
    assert json.loads(project_manager.manifest)["Core Thesis"] == "Refined"
    assert any(payload.get("type") == "hide_status" for payload in target.payloads)


def _lines_step():
    return DefaultBlueprints.get_manifest_update_steps()[1]


def _run_lines(text, manifest='{"Goals": ["Finish chapter two"]}'):
    router, target, pm = _router_for(_lines_step(), _ProjectManager(manifest))
    router._handle_step_complete("update_project_manifest", text, "{}")
    result = next(p for p in target.payloads if p["type"].startswith("manifest_"))
    return result, json.loads(pm.manifest)


def test_line_changes_are_merged_and_shown_without_touching_other_entries():
    result, saved = _run_lines("SET Core Thesis = Ranked ballots raise turnout in city elections.\n"
                               "ADD Goals = Compare four cities\nADD Major Topics = Turnout: young voters; cost")
    assert result["type"] == "manifest_updated" and result["changes"]["Goals"] == "Compare four cities"
    assert saved["Goals"] == ["Finish chapter two", "Compare four cities"]
    assert saved["Core Thesis"] == "Ranked ballots raise turnout in city elections."


def test_none_is_a_finished_check_and_changes_nothing():
    result, saved = _run_lines("NONE")
    assert result["status"] == "skipped" and saved == {"Goals": ["Finish chapter two"]}


def test_copied_instructions_are_never_saved():
    for text in ("SET Core Thesis = A general description of the project's goals",
                 "SET Core Thesis = <the project's actual thesis in one specific sentence>",
                 '{"action": "update", "changes": {"Goals": "a general description of the project goals"}}'):
        result, saved = _run_lines(text)
        assert result.get("status") == "failed", text
        assert saved == {"Goals": ["Finish chapter two"]}


def test_adding_to_a_section_written_as_one_text_keeps_the_users_text():
    _result, saved = _run_lines("ADD Goals = Compare four cities", '{"Goals": "Win the grant"}')
    assert saved["Goals"] == ["Win the grant", "Compare four cities"]


def test_a_json_answer_to_the_line_request_is_still_understood():
    _result, saved = _run_lines('{"action": "update", "changes": {"Decisions": ["Use interviews"]}}')
    assert saved["Decisions"] == ["Use interviews"] and saved["Goals"] == ["Finish chapter two"]
