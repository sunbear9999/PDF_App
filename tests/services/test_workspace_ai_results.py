"""Workspace generative tools: registry, blueprints, prompts, context and result checking."""
import json

from core.api.workspace_ai import WorkspaceAIApi
from core.engine.default_blueprints import DefaultBlueprints
from core.models.workspace_models import EdgeModel, NodeModel, WorkspaceModel
from core.prompt_manager import PromptManager
from core.registries import build_default_workspace_ai_tool_registry
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.services.knowledge import workspace_ai_results as R

ID_MAP = {"n1": "real-1", "n2": "real-2", "n3": "real-3"}


def test_only_outline_weakpoints_and_group_remain_and_say_they_are_generative():
    tools = list(build_default_workspace_ai_tool_registry().iter_mount("workspace_context_menu"))
    assert [t.id for t in tools] == ["workspace.ai.outline", "workspace.ai.weakpoints", "workspace.ai.group"]
    assert all("generative AI" in t.label and "model" in t.description for t in tools)
    assert [t.result_kind for t in tools] == ["text", "issues", "groups"]
    names = " ".join(f"{d.id} {getattr(d, 'name', '')}" for d in build_default_blueprint_registry().all()).lower()
    for removed in ("organize workspace", "find workspace connections", "fill workspace graph", "consolidate nodes"):
        assert removed not in names


def test_blueprints_use_prompt_keys_a_model_role_and_no_board_writes():
    prompts = PromptManager.DEFAULT_PROMPTS
    for factory in (DefaultBlueprints.get_workspace_outline_blueprint, DefaultBlueprints.get_workspace_weakpoints_blueprint,
                    DefaultBlueprints.get_workspace_group_blueprint):
        step = factory().steps[0]
        assert step.model_role == "main_answer_model" and step.model == "{selected_model}"
        assert step.ui_format == "silent" and step.required_context == []   # board data only once, in the query
        for text in (step.system_prompt, step.inputs["query"]):
            key = text.strip("{}").split(":", 1)[1]
            assert key in prompts and prompts[key]
    assert "{workspace_data}" in prompts["Workspace Weakpoints Query"]
    assert "at most 6" in prompts["Workspace Weakpoints System"]
    assert "never change the board" in prompts["AI Group Worker"]
    assert DefaultBlueprints.get_workspace_weakpoints_blueprint().steps[0].output_schema
    assert DefaultBlueprints.get_workspace_group_blueprint().steps[0].output_schema


def test_context_carries_types_relations_and_counts():
    model = WorkspaceModel(workspace_id=1, nodes=[
        NodeModel("a", "", "Scale helps", "#fff", True, 0, 0, 100, 50, entity_type="entity.claim",
                  entity_properties={"argument_role": "thesis", "computed_metrics": {
                      "supporting_evidence_count": 2, "unique_source_count": 1}}),
        NodeModel("b", "Score rose", "", "#fff", False, 0, 0, 100, 50, entity_type="entity.quote")],
        edges=[EdgeModel("e", "b", "a", "supports", "#888", 1, relation_type="relation.supports")])
    api = WorkspaceAIApi(None)
    data = json.loads(api.build_ai_context(model, ["text", "edges", "argument"]))
    assert data["nodes"][0] == {"id": "n1", "text": "Scale helps", "type": "claim", "role": "thesis",
                                "counts": {"for": 2, "sources": 1}}
    assert data["edges"] == [{"source": "n2", "target": "n1", "label": "supports", "relation": "supports"}]
    assert api.ai_to_real_id == {"n1": "a", "n2": "b"}


def test_weakpoints_are_checked_and_capped():
    raw = json.dumps({"weakpoints": [
        {"cards": ["n1", "n9"], "problem": "single_source", "why": "Only one paper.", "next_step": "Find a second."},
        {"cards": ["n2"], "problem": "made_up_kind", "why": "Odd.", "next_step": ""},
        {"cards": ["n3"], "problem": "vague_claim", "why": ""},
    ] + [{"cards": ["n1"], "problem": "vague_claim", "why": f"w{i}"} for i in range(10)]})
    rows = R.parse_weakpoints(raw, ID_MAP)
    assert rows[0] == {"problem": "single_source", "label": "Only one source", "why": "Only one paper.",
                       "next_step": "Find a second.", "node_ids": ["real-1"]}   # invented n9 dropped
    assert rows[1]["problem"] == "other"
    assert len(rows) == R.MAX_WEAKPOINTS                                          # empty "why" skipped, capped
    assert R.parse_weakpoints("A long rambling essay about the board.", ID_MAP) is None


def test_groups_need_two_real_cards_and_never_share_a_card():
    raw = {"groups": [{"label": "Compute access", "cards": ["n1", "n2"], "reason": "Both on chips."},
                      {"label": "Reuse", "cards": ["n2", "n3"], "reason": "n2 already used"},
                      {"label": "Ghost", "cards": ["n7", "n8"]}]}
    assert R.parse_groups(raw, ID_MAP) == [{"label": "Compute access", "reason": "Both on chips.",
                                             "node_ids": ["real-1", "real-2"]}]


def test_outline_citations_become_card_titles():
    text = "## Thesis\n- Scale helps [n1, n2]\n- Unknown [n9]"
    out = R.cite_cards(text, ID_MAP, {"real-1": "Scale helps", "real-2": "Score rose"})
    assert "[“Scale helps”; “Score rose”]" in out and "[n9]" in out
