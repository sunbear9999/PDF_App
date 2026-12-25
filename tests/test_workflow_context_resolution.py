import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.engine.action_model import AIActionBlueprint, ActionStep
from core.engine.master_runner import MasterActionRunner
from core.engine.steps.llm_query_step import LLMQueryStep
from core.engine.steps.rag_search_step import RagSearchStep
from core.plugins.plugin_step_protocol import StepContext
from core.models.workspace_models import NodeModel, WorkspaceModel
from core.engine.workflow_context import (
    WorkflowContextResolver,
    load_global_ai_settings,
)
from gui.docks.unified_research.components.context_filter_dialog import ContextFilterDialog
from core.engine.default_blueprints import DefaultBlueprints


APP = QApplication.instance() or QApplication([])


class _ProjectManager:
    def __init__(self, metadata=None):
        self.metadata = metadata or {}

    def get_metadata(self, key, default=None):
        return self.metadata.get(key, default)

    def get_all_tags(self):
        return []

    def list_sources(self):
        return []


def _manifest_blueprint():
    return AIActionBlueprint(
        name="context-test",
        description="",
        steps=[ActionStep(
            step_id="manifest_router",
            step_type="BRANCH",
            inputs={"logic": "state.get('allow_manifest_updates', False) == True"},
            required_context=["manifest"],
        )],
    )


def test_visual_filter_defaults_are_runtime_defaults_when_metadata_is_empty():
    pm = _ProjectManager({
        "global_ai_settings": "{}",
        "project_manifest": '{"Core Thesis": "Test"}',
    })

    settings = load_global_ai_settings(pm)
    state = WorkflowContextResolver(pm).resolve(_manifest_blueprint(), {})

    assert settings["include_manifest"] is True
    assert settings["allow_manifest_updates"] is True
    assert state["project_manifest"] == '{"Core Thesis": "Test"}'
    assert state["allow_manifest_updates"] is True
    assert state["selected_nodes"] == ""
    assert state["manifest_permissions"] == ""


def test_filter_dialog_defaults_match_runtime_and_autopilot_preserves_them():
    dialog = ContextFilterDialog(
        _ProjectManager({"global_ai_settings": "{}"}),
        [], [], "OR", {},
    )

    assert dialog.chk_include_manifest.isChecked() is True
    assert dialog.chk_allow_manifest_updates.isChecked() is True
    dialog.chk_autopilot.setChecked(True)
    assert dialog.chk_include_manifest.isChecked() is True
    assert dialog.chk_allow_manifest_updates.isChecked() is True
    assert dialog.chk_allow_manifest_updates.isEnabled() is False
    dialog.close()


def test_runner_hydration_makes_manifest_router_follow_filter_state():
    pm = _ProjectManager({"global_ai_settings": "{}", "project_manifest": "{}"})
    blueprint = _manifest_blueprint()
    runner = MasterActionRunner(blueprint, {}, project_manager=pm)

    runner._hydrate_workflow_context()
    router = blueprint.steps[0]
    passed = runner._run_branch(router, router.inputs)

    assert passed is True


def test_branch_does_not_relabel_child_execution_failure_as_false_logic():
    step = ActionStep(
        step_id="manifest_router",
        step_type="BRANCH",
        inputs={"logic": "state.get('allow_manifest_updates', False) == True"},
        if_true=[ActionStep(step_id="update_project_manifest")],
    )
    runner = MasterActionRunner(
        AIActionBlueprint(name="branch-errors", description="", steps=[step]),
        {"allow_manifest_updates": True},
    )
    emitted_errors = []
    runner.error.connect(emitted_errors.append)
    runner._execute_step_list = lambda *args, **kwargs: (_ for _ in ()).throw(
        ConnectionError("RemoteDisconnected")
    )

    with pytest.raises(ConnectionError, match="RemoteDisconnected"):
        runner._run_branch(step, step.inputs)

    assert emitted_errors == []


def test_disabled_context_filters_cap_caller_requests_and_clear_manifest():
    pm = _ProjectManager({
        "global_ai_settings": json.dumps({
            "include_manifest": False,
            "allow_manifest_updates": False,
            "rag_enabled": False,
        }),
        "project_manifest": '{"private": true}',
    })

    state = WorkflowContextResolver(pm).resolve(
        _manifest_blueprint(),
        {
            "include_manifest": True,
            "allow_manifest_updates": True,
            "rag_enabled": True,
        },
    )

    assert state["project_manifest"] == ""
    assert state["include_manifest"] is False
    assert state["allow_manifest_updates"] is False
    assert state["rag_enabled"] is False
    assert state["autopilot_disable_rag"] is True


def test_selected_workspace_filter_hydrates_only_the_current_selection():
    selected = NodeModel(
        id="selected", quote="", note="Selected idea", color="#111111",
        is_custom=True, x=0, y=0, width=100, height=50,
    )
    ignored = NodeModel(
        id="ignored", quote="", note="Ignored idea", color="#222222",
        is_custom=True, x=0, y=0, width=100, height=50,
    )
    pm = _ProjectManager({
        "global_ai_settings": json.dumps({"include_selected_nodes": True}),
    })
    pm.get_workspace_data = lambda _workspace_id=1: WorkspaceModel(
        workspace_id=1, nodes=[selected, ignored]
    )

    state = WorkflowContextResolver(pm).resolve(
        AIActionBlueprint(name="custom", description="", steps=[]),
        {"_selected_workspace_node_ids": ["selected"]},
    )

    assert "Selected idea" in state["selected_nodes"] and "Ignored idea" not in state["selected_nodes"]


def test_selected_cards_are_read_from_the_board_that_is_open():
    def board(number):
        return WorkspaceModel(workspace_id=number, nodes=[NodeModel(
            id="same-id", quote="", note=f"Card on board {number}", color="#111111",
            is_custom=True, x=0, y=0, width=100, height=50)])
    pm = _ProjectManager({"global_ai_settings": json.dumps({"include_selected_nodes": True})})
    pm.get_workspace_data = lambda workspace_id=1: board(workspace_id)
    state = WorkflowContextResolver(pm).resolve(
        AIActionBlueprint(name="custom", description="", steps=[]),
        {"_selected_workspace_node_ids": ["same-id"], "_open_workspace_id": 3})
    assert "Card on board 3" in state["selected_nodes"]


def test_saved_analysis_filter_hydrates_context_for_custom_blueprints():
    pm = _ProjectManager({
        "global_ai_settings": json.dumps({"search_analyses": True}),
        "active_rag_docs": json.dumps(["paper.pdf"]),
    })
    pm.list_sources = lambda: [{"path": "/project/paper.pdf"}]
    pm.get_analysis_templates = lambda: [{"id": "claims", "title": "Claims"}]
    pm.get_document_analyses = lambda path, template_id: [
        {"chunk_index": 0, "json_data": '{"claim": "Supported"}'}
    ] if path.endswith("paper.pdf") and template_id == "claims" else []
    blueprint = AIActionBlueprint(
        name="custom-analysis",
        description="",
        steps=[ActionStep(
            step_id="answer",
            step_type="LLM_QUERY",
            required_context=["analyses"],
        )],
    )

    state = WorkflowContextResolver(pm).resolve(blueprint, {})

    assert '"template": "Claims"' in state["analysis_context"]
    assert "Supported" in state["analysis_context"]


class _LLM:
    def __init__(self):
        self.kwargs = None

    def query(self, **kwargs):
        self.kwargs = kwargs
        return "answer"


class _Prompts:
    def __init__(self):
        self.requested = []

    def get_prompt(self, key):
        self.requested.append(key)
        return {
            "General Assistant": "General system prompt.",
            "Manifest Update Directive": "MUTATE MANIFEST",
            "Context Inject - Manifest": "MANIFEST: {project_manifest}",
        }.get(key, "")


def test_llm_step_does_not_inject_manifest_when_filter_disables_it():
    llm = _LLM()
    prompts = _Prompts()
    step = ActionStep(
        step_id="answer",
        step_type="LLM_QUERY",
        prompt_key="General Assistant",
        required_context=["manifest"],
        allow_manifest_updates=True,
    )
    context = StepContext(
        llm_manager=llm,
        prompt_manager=prompts,
        state={
            "selected_model": "model",
            "include_manifest": False,
            "allow_manifest_updates": True,
            "project_manifest": '{"private": true}',
        },
    )
    context._step_proxy = step

    LLMQueryStep().execute(context, {"query": "hello", "_resolved_model": "model"})

    assert "Manifest Update Directive" not in prompts.requested
    assert "Context Inject - Manifest" not in prompts.requested
    assert "private" not in llm.kwargs["custom_system_prompt"]


def test_rag_step_honors_global_rag_filter_before_retrieval():
    result = RagSearchStep().execute(
        StepContext(state={"rag_enabled": False}),
        {"queries": ["ignored"], "_ui_format": "silent"},
    )

    assert result.raw_value == ""


def test_default_chat_deep_research_uses_one_stateful_multi_query_search():
    blueprint = DefaultBlueprints.get_universal_chat_blueprint(None)
    rag_branch = blueprint.steps[0]
    targeted = next(
        step for step in rag_branch.if_true
        if step.step_id == "run_targeted_research"
    )
    answer = next(step for step in blueprint.steps if step.step_id == "chat_response")

    assert targeted.step_type == "RAG_SEARCH"
    assert targeted.inputs["queries"] == "{research_plan}"
    assert answer.show_reasoning is False
