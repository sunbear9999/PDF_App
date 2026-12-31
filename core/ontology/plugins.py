"""Class-based ontology node and edge plugins (core and plugin-contributed)."""
from __future__ import annotations

from abc import ABC
from typing import Any, Callable, Dict, List, Optional

from core.models.ontology_model import EntityType, RelationType
from core.ontology.blueprints import (
    ActionDefinition, ComputedMetricDefinition, EntityBlueprint, FieldDefinition,
    RelationBlueprint, RelationTrait, RenderBlockDefinition, VisualStyleDefinition,
)
from core.ontology import rollup_contract, type_groups
from core.ontology.rollups import rollup_metrics

# Badges every evidence-weighed node shows (Claim, Counterargument, Reasoning), in order.
EVIDENCE_RENDER_BLOCKS = [
    RenderBlockDefinition("body", "text", "properties.text", "Text"),
    *[RenderBlockDefinition(key.split("_")[0], "metric_badge", "metrics." + key, label)
      for key, label, _role in rollup_contract.BADGES],
    RenderBlockDefinition("confidence", "metric_badge", "metrics." + rollup_contract.METRIC_CONFIDENCE, "Conf"),
]

# Claim adds the at-a-glance blocks: balance bar, role/status chips and warnings.
CLAIM_RENDER_BLOCKS = [
    RenderBlockDefinition("role", "chip", "properties.argument_role", "Role"),
    RenderBlockDefinition("balance", "balance_bar", "metrics", "Balance"),
    *EVIDENCE_RENDER_BLOCKS,
    RenderBlockDefinition("gaps", "metric_badge", "metrics." + rollup_contract.METRIC_GAPS, "Gaps"),
    RenderBlockDefinition("corroboration", "chip", "metrics." + rollup_contract.METRIC_SUPPORTING_SOURCES, "Corroboration"),
    RenderBlockDefinition("assumptions", "chip", "metrics." + rollup_contract.METRIC_ASSUMPTIONS, "Assumes"),
    RenderBlockDefinition("suggested", "chip", "metrics." + rollup_contract.METRIC_SUGGESTED_STATUS, "Suggested"),
    RenderBlockDefinition("superseded", "chip", "metrics." + rollup_contract.METRIC_SUPERSEDED_BY, "Superseded by"),
]

class BaseOntologyNodePlugin(ABC):
    type_key: str = EntityType.TEXT.value
    display_name: str = "Text"
    description: str = ""
    default_properties: Dict[str, Any] = {}
    default_state: Dict[str, Any] = {"is_verified": True, "ai_generated": False}
    fields: List[FieldDefinition] = []
    render_blocks: List[RenderBlockDefinition] = []
    action_ids: List[str] = ["entity.edit", "entity.color", "entity.resize", "entity.change_type", "entity.connect"]
    extraction_hints: Dict[str, Any] = {}
    requires_source: bool = False
    plugin_id: Optional[str] = None
    prompt_keys: List[str] = []
    on_created_intents: List[str] = []
    on_updated_intents: List[str] = []
    visual_style: VisualStyleDefinition = VisualStyleDefinition("#333333")
    deprecated: bool = False
    alias_of: str = ""
    metric_profile: List[str] = []
    source_counting: str = "none"
    help: str = ""

    @classmethod
    def data_schema(cls) -> Dict[str, Any]:
        return {
            "type": cls.type_key,
            "properties": {field_def.key: field_def.value_type for field_def in cls.fields},
            "required": [field_def.key for field_def in cls.fields if field_def.default is None],
        }

    @classmethod
    def validate_properties(cls, properties: Dict[str, Any], prompt_manager=None) -> Dict[str, Any]:
        merged = dict(cls.default_properties)
        merged.update(properties or {})
        return merged

    @classmethod
    def calculate_metrics(cls, entity, relations, get_entity: Callable[[str], Optional[Any]]) -> Dict[str, Any]:
        return {}

    @classmethod
    def on_double_click(cls, entity, graph_context=None) -> List[ActionDefinition]:
        return []

    @classmethod
    def on_connection(cls, entity, target_node, relation=None, graph_context=None) -> List[ActionDefinition]:
        return []

    @classmethod
    def to_blueprint(cls) -> EntityBlueprint:
        metric_defs = [
            ComputedMetricDefinition(key, label, lambda entity, relations, get_entity, k=key: cls.calculate_metrics(entity, relations, get_entity).get(k))
            for key, label in cls.metric_labels().items()
        ]
        return EntityBlueprint(
            type_key=cls.type_key,
            display_name=cls.display_name,
            description=cls.description,
            default_properties=dict(cls.default_properties),
            default_state=dict(cls.default_state),
            fields=list(cls.fields),
            render_blocks=list(cls.render_blocks),
            action_ids=list(cls.action_ids),
            computed_metrics=metric_defs,
            extraction_hints=dict(cls.extraction_hints),
            requires_source=cls.requires_source,
            plugin_id=cls.plugin_id,
            on_created_intents=list(cls.on_created_intents),
            on_updated_intents=list(cls.on_updated_intents),
            visual_style=cls.visual_style,
            deprecated=cls.deprecated,
            alias_of=cls.alias_of,
            metric_profile=list(cls.metric_profile),
            source_counting=cls.source_counting,
            help=cls.help,
        )

    @classmethod
    def metric_labels(cls) -> Dict[str, str]:
        return {}

class BaseOntologyEdgePlugin(ABC):
    type_key: str = RelationType.BASIC.value
    display_name: str = "Connection"
    description: str = ""
    traits: List[RelationTrait] = []
    valid_source_types: List[str] = ["*"]
    valid_target_types: List[str] = ["*"]
    default_properties: Dict[str, Any] = {}
    default_state: Dict[str, Any] = {"is_verified": True}
    fields: List[FieldDefinition] = []
    plugin_id: Optional[str] = None
    prompt_keys: List[str] = []
    visual_style: VisualStyleDefinition = VisualStyleDefinition()
    group: str = ""
    sentence: str = ""
    deprecated: bool = False
    alias_of: str = ""
    rollup: Any = None
    help: str = ""

    @classmethod
    def data_schema(cls) -> Dict[str, Any]:
        return {
            "type": cls.type_key,
            "properties": {field_def.key: field_def.value_type for field_def in cls.fields},
        }

    @classmethod
    def validate_properties(cls, properties: Dict[str, Any], prompt_manager=None) -> Dict[str, Any]:
        merged = dict(cls.default_properties)
        merged.update(properties or {})
        return merged

    @classmethod
    def calculate_metrics(cls, relation, graph_context=None) -> Dict[str, Any]:
        strength = relation.properties.get("strength", relation.properties.get("confidence", 1.0))
        try:
            strength = max(0.0, min(1.0, float(strength)))
        except Exception:
            strength = 1.0
        return {"support_weight": strength}

    @classmethod
    def on_connection(cls, source_node, target_node, graph_context=None) -> List[ActionDefinition]:
        return []

    @classmethod
    def to_blueprint(cls) -> RelationBlueprint:
        return RelationBlueprint(
            type_key=cls.type_key,
            display_name=cls.display_name,
            description=cls.description,
            traits=list(cls.traits),
            valid_source_types=list(cls.valid_source_types),
            valid_target_types=list(cls.valid_target_types),
            default_properties=dict(cls.default_properties),
            default_state=dict(cls.default_state),
            fields=list(cls.fields),
            plugin_id=cls.plugin_id,
            visual_style=cls.visual_style,
            group=cls.group,
            sentence=cls.sentence,
            deprecated=cls.deprecated,
            alias_of=cls.alias_of,
            rollup=cls.rollup,
            help=cls.help,
        )

class EvidenceNodePlugin(BaseOntologyNodePlugin):
    type_key = EntityType.EVIDENCE.value
    display_name = "Evidence"
    description = "A source-backed item that supports or refutes a claim."
    default_properties = {"strength": 1.0, "status": "supports"}
    fields = [
        FieldDefinition("strength", "Strength", "float", 1.0, minimum=0.0, maximum=1.0),
        FieldDefinition("status", "Status", "string", "supports", choices=["supports", "refutes", "mixed", "unclear"]),
    ]
    requires_source = True
    deprecated = True
    alias_of = EntityType.QUOTE.value
    action_ids = [*BaseOntologyNodePlugin.action_ids, "entity.make_claim"]
    prompt_keys = ["Ontology Evidence Extraction Schema"]
    visual_style = VisualStyleDefinition("#2d6a4f")

class ClaimNodePlugin(BaseOntologyNodePlugin):
    type_key = EntityType.CLAIM.value
    display_name = "Claim"
    description = "An assertion whose confidence is calculated from connected evidence."
    default_properties = {"confidence": 0.0, "claim_type": "factual", "argument_role": "claim", "stance": "",
                          "scope_summary": "", "epistemic_status": "draft"}
    fields = [
        FieldDefinition("argument_role", "Role", "string", "claim",
                        choices=["thesis", "claim", "counterargument", "warrant", "limitation"], widget="dropdown",
                        help="What this claim does in your argument."),
        FieldDefinition("stance", "Stance", "string", "", choices=["", "pro", "con", "nuanced"], widget="dropdown",
                        help="Whether it argues for, against, or a nuanced middle."),
        FieldDefinition("scope_summary", "Scope", "string", "", help="Where it holds (population, time, place)."),
        FieldDefinition("epistemic_status", "Status", "string", "draft",
                        choices=["draft", "contested", "supported", "settled"], widget="dropdown",
                        help="Your judgment; the card suggests one from the evidence but never changes yours."),
        FieldDefinition("claim_type", "Claim Type", "string", "factual"),
        FieldDefinition("confidence", "Confidence", "float", 0.0, minimum=0.0, maximum=1.0, widget="slider",
                        help="Used only while no evidence is connected."),
    ]
    action_ids = ["entity.edit", "entity.color", "entity.resize", "entity.change_type", "entity.connect", "entity.toggle_children", "entity.generate_counterargument"]
    render_blocks = list(CLAIM_RENDER_BLOCKS)
    metric_profile = [key for key, _label, _role in rollup_contract.BADGES]
    source_counting = "rollup"
    prompt_keys = ["Ontology Claim Extraction Schema", "Generate Counter Argument Query"]
    visual_style = VisualStyleDefinition("#7f4f24")

    @classmethod
    def metric_labels(cls) -> Dict[str, str]:
        return dict(rollup_contract.METRIC_LABELS)

    @classmethod
    def calculate_metrics(cls, entity, relations, get_entity):
        from core.ontology.registry import OntologyRegistry
        return rollup_metrics(entity, relations, get_entity, OntologyRegistry())

class SupportsEdgePlugin(BaseOntologyEdgePlugin):
    type_key = RelationType.SUPPORTS.value
    display_name = "Supports"
    description = "Positive evidentiary support."
    traits = [RelationTrait.EVIDENTIARY]
    valid_source_types = list(type_groups.EVIDENCE_SOURCES)
    valid_target_types = list(type_groups.ARGUMENT_TARGETS)
    default_properties = {"strength": 1.0, "confidence": 1.0}
    visual_style = VisualStyleDefinition("#00aa66", "solid", "+", 3)
    group = "Evidence"
    sentence = "{source} supports {target}"
    help = "Counts as For on the target; evidence behind the source flows through."
    fields = [
        FieldDefinition("strength", "Strength", "float", 1.0, minimum=0.0, maximum=1.0, widget="slider",
                        help="How strongly the source bears on the target."),
        FieldDefinition("confidence", "Confidence", "float", 1.0, minimum=0.0, maximum=1.0, widget="slider",
                        help="How sure you are this link is right."),
        FieldDefinition("description", "Description", "string", "", help="Why these two are connected."),
    ]

class RefutesEdgePlugin(SupportsEdgePlugin):
    type_key = RelationType.REFUTES.value
    display_name = "Refutes"
    description = "Negative evidentiary support against a claim."
    deprecated = True
    alias_of = RelationType.CONTRADICTS.value
    visual_style = VisualStyleDefinition("#d94848", "dash", "-", 3)

class ContradictsEdgePlugin(RefutesEdgePlugin):
    type_key = RelationType.CONTRADICTS.value
    display_name = "Contradicts"
    description = "Evidence or an argument against the target."
    deprecated = False
    alias_of = ""
    group = "Evidence"
    sentence = "{source} contradicts {target}"
    help = "Counts as Against on the target; evidence behind the source flows through with flipped sign."
    fields = SupportsEdgePlugin.fields + [
        FieldDefinition("opposition_mode", "How", "string", "direct", choices=["direct", "empirical", "logical", "refutes"],
                        widget="dropdown", help="Direct denial, conflicting data, a logical flaw, or an outright refutation."),
    ]
    default_properties = {"strength": 1.0, "confidence": 1.0, "opposition_mode": "direct"}
    visual_style = VisualStyleDefinition("#e03131", "dashdot", "!", 3)

class ImpliesEdgePlugin(BaseOntologyEdgePlugin):
    type_key = RelationType.IMPLIES.value
    display_name = "Implies"
    description = "A claim-to-claim inferential implication."
    group = "Argument"
    sentence = "{source} implies {target}"
    help = "If the source holds, so does the target; its evidence flows on, halved per step."
    traits = [RelationTrait.HIERARCHICAL, RelationTrait.SEMANTIC]
    valid_source_types = [EntityType.CLAIM.value, EntityType.FINDING.value, EntityType.REASONING.value]
    valid_target_types = [EntityType.CLAIM.value, EntityType.FINDING.value]
    default_properties = {"confidence": 0.75, "reasoning_note": ""}
    visual_style = VisualStyleDefinition("#4c6ef5", "solid", "→", 2)
    fields = [
        FieldDefinition("confidence", "Confidence", "float", 0.75, minimum=0.0, maximum=1.0),
        FieldDefinition("reasoning_note", "Reasoning Note", "string", ""),
    ]
