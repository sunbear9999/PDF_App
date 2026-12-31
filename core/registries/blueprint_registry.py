from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.engine.action_model import AIActionBlueprint
from core.engine.default_blueprints import DefaultBlueprints


def _get_methodology_brainstorm(pm, ui_target):
    from core.engine.blueprints.methodology_brainstorm import get_methodology_brainstorm_blueprint
    return get_methodology_brainstorm_blueprint(pm, ui_target=ui_target)


def _get_chart_analysis():
    from core.engine.blueprints.chart_vision import build_chart_analysis_blueprint
    return build_chart_analysis_blueprint()


BlueprintFactory = Callable[..., AIActionBlueprint]


@dataclass
class BlueprintDefinition:
    id: str
    label: str
    description: str
    factory: BlueprintFactory
    mount_points: List[str] = field(default_factory=list)
    plugin_id: Optional[str] = None
    capabilities: List[str] = field(default_factory=list)
    required_inputs: List[Dict[str, Any]] = field(default_factory=list)
    produced_outputs: List[str] = field(default_factory=list)
    side_effects: List[str] = field(default_factory=list)
    human_checkpoints: List[str] = field(default_factory=list)
    agent_visible: bool = True

    def create(self, *args, **kwargs) -> AIActionBlueprint:
        blueprint = self.factory(*args, **kwargs)
        blueprint.name = blueprint.name or self.label
        copied = copy.deepcopy(blueprint)
        setattr(copied, "_registry_id", self.id)
        setattr(copied, "_registry_label", self.label)
        setattr(copied, "_plugin_id", self.plugin_id)
        return copied

    def as_agent_tool(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "capabilities": list(self.capabilities),
            "required_inputs": copy.deepcopy(self.required_inputs),
            "produced_outputs": list(self.produced_outputs),
            "side_effects": list(self.side_effects),
            "human_checkpoints": list(self.human_checkpoints),
            "mount_points": list(self.mount_points),
            "plugin_id": self.plugin_id,
        }


class BlueprintRegistry:
    def __init__(self):
        self._definitions: Dict[str, BlueprintDefinition] = {}

    def register(self, definition: BlueprintDefinition):
        self._definitions[definition.id] = definition

    def unregister(self, blueprint_id: str):
        self._definitions.pop(blueprint_id, None)

    def remove_by_plugin(self, plugin_id: str) -> None:
        self._definitions = {bid: d for bid, d in self._definitions.items()
                             if d.plugin_id != plugin_id}

    def get(self, blueprint_id: str) -> Optional[BlueprintDefinition]:
        return self._definitions.get(blueprint_id)

    def create(self, blueprint_id: str, *args, **kwargs) -> Optional[AIActionBlueprint]:
        definition = self.get(blueprint_id)
        return definition.create(*args, **kwargs) if definition else None

    def iter_mount(self, mount_point: str) -> Iterable[BlueprintDefinition]:
        for definition in self._definitions.values():
            if mount_point in definition.mount_points:
                yield definition

    def all(self) -> Iterable[BlueprintDefinition]:
        return self._definitions.values()

    def agent_tools(self) -> List[Dict[str, Any]]:
        return [d.as_agent_tool() for d in self._definitions.values() if d.agent_visible]


def build_default_blueprint_registry() -> BlueprintRegistry:
    from core.engine.blueprints.process_source import get_source_processing_blueprint
    registry = BlueprintRegistry()
    defaults = [
        BlueprintDefinition("intelligence_process_source", "Process source intelligence", "Run a local source-processing plan without generative calls.", get_source_processing_blueprint,
                            ["intelligence_processing"], side_effects=["intelligence_artifacts"], produced_outputs=["source_processing_result"], agent_visible=False),
        BlueprintDefinition("Chat - Universal Agent", "Chat - Universal Agent", "Universal document chat workflow.", lambda pm=None, **_: DefaultBlueprints.get_universal_chat_blueprint(pm), ["chat_dock", "notes_dock", "data_dock"], capabilities=["answer_with_rag", "summarize_documents", "extract_inline_citations"], produced_outputs=["answer", "citation_cards"]),
        BlueprintDefinition(
            "project_manifest_update",
            "Project Manifest Update",
            "Review a completed answer and persist durable project context without delaying the answer workflow.",
            lambda pm=None, ui_target="chat_dock", **_: DefaultBlueprints.get_project_manifest_update_blueprint(
                pm, ui_target=ui_target
            ),
            [],
            capabilities=["update_project_manifest"],
            produced_outputs=["manifest_update_status"],
            side_effects=["project_manifest_update"],
            agent_visible=False,
        ),
        BlueprintDefinition(
            "Search Terms", "Search Terms", "Generate reusable search terms.",
            lambda pm=None, model="{selected_model}", **_: DefaultBlueprints.get_search_terms_blueprint(pm, model=model),
            ["search_tab", "notes_dock", "data_dock"],
            capabilities=["generate_search_queries", "source_discovery"],
            required_inputs=[
                {"key": "goal", "type": "text", "label": "Research goal"},
                {"key": "term_count", "type": "int", "label": "Number of queries", "default": 5, "min": 1, "max": 12},
            ],
            produced_outputs=["search_terms"],
        ),
        BlueprintDefinition("Group Selected Nodes", "Group Selected Nodes", "Suggest themes that group selected workspace cards; the user approves each before it is applied.", DefaultBlueprints.get_workspace_group_blueprint, ["workspace"], capabilities=["group_evidence"], produced_outputs=["group_suggestions"]),
        BlueprintDefinition("Generate Workspace Outline", "Generate Workspace Outline", "Draft a paper outline from workspace cards, citing the cards each point uses.", DefaultBlueprints.get_workspace_outline_blueprint, ["workspace"], capabilities=["outline_from_workspace"], produced_outputs=["outline"]),
        BlueprintDefinition("Identify Workspace Weakpoints", "Identify Workspace Weakpoints", "List up to six specific weak spots in a workspace argument, each with its cards and a next step.", DefaultBlueprints.get_workspace_weakpoints_blueprint, ["workspace"], capabilities=["gap_analysis", "argument_review"], produced_outputs=["weakpoints"]),
        BlueprintDefinition("Brainstorming", "Brainstorming", "Strategy and brainstorming workflow.", lambda pm=None, prompt_key="Brainstorm System - Default", **_: DefaultBlueprints.get_brainstorm_blueprint(pm, prompt_key), ["brainstorm_dock", "notes_dock", "essay_dock"], capabilities=["brainstorm_topics", "refine_research_direction"], required_inputs=[{"key": "query", "type": "text", "label": "Prompt"}], produced_outputs=["ideas"]),
        BlueprintDefinition(
            "Methodology Brainstorm", "Methodology Brainstorm",
            "Plan research with guidance from the Methodology Library: finds methods passages, answers from them, checks every citation.",
            lambda pm=None, ui_target="brainstorm_dock", **_: _get_methodology_brainstorm(pm, ui_target),
            ["brainstorm_tab"], capabilities=["brainstorm", "methodology_guidance"],
            required_inputs=[{"key": "query", "type": "text_area", "label": "Your research question"}],
            produced_outputs=["brainstorm_response", "methodology_sources"]),
        BlueprintDefinition(
            "Analyze Selected Chart", "Analyze Selected Chart",
            "Prompt-managed conversion of a chart image into structured data (titles, series, values, evidence status).",
            lambda **_: _get_chart_analysis(),
            ["data_dock"],
            capabilities=["chart_to_data", "vision_extraction"],
            required_inputs=[{"key": "selection_images", "type": "image_list", "label": "Chart image(s)"}],
            produced_outputs=["chart_analysis_result"],
            agent_visible=False,
        ),
    ]
    from core.registries import local_features
    for definition in [*defaults, *local_features.call("blueprints", default=())]:
        registry.register(definition)
    return registry
