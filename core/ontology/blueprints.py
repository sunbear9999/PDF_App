"""Ontology value objects: field, render, action and style definitions plus blueprints."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional

class RelationTrait(str, Enum):
    HIERARCHICAL = "trait.hierarchical"
    CAUSAL = "trait.causal"
    SEMANTIC = "trait.semantic"
    EVIDENTIARY = "trait.evidentiary"
    TEMPORAL = "trait.temporal"
    CITATIONAL = "trait.citational"
    AUTHORSHIP = "trait.authorship"

@dataclass(frozen=True)
class FieldDefinition:
    key: str
    label: str
    value_type: str = "string"
    default: Any = None
    editable: bool = True
    choices: List[Any] = field(default_factory=list)
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    help: str = ""            # one line shown under the field in the inspector
    widget: str = ""          # "", "slider", "dropdown", "sentence_choice", "toggle"
    hidden: bool = False      # not shown in the inspector at all
    system: bool = False      # autofilled; shown read-only

@dataclass(frozen=True)
class RenderBlockDefinition:
    id: str
    block_type: str
    source: str
    label: str = ""
    visible_when: Optional[Callable[[Any], bool]] = None

@dataclass(frozen=True)
class ActionDefinition:
    id: str
    label: str
    intent: str
    contexts: List[str] = field(default_factory=list)
    icon: str = ""
    tooltip: str = ""

@dataclass(frozen=True)
class ComputedMetricDefinition:
    key: str
    label: str
    compute: Callable[[Any, Iterable[Any], Callable[[str], Optional[Any]]], Any]

@dataclass(frozen=True)
class VisualStyleDefinition:
    color: str = "#888888"
    line_style: str = "solid"
    icon: str = ""
    weight: int = 2

@dataclass
class EntityBlueprint:
    type_key: str
    display_name: str
    description: str
    default_properties: Dict[str, Any] = field(default_factory=dict)
    default_state: Dict[str, Any] = field(default_factory=lambda: {"is_verified": True, "ai_generated": False})
    fields: List[FieldDefinition] = field(default_factory=list)
    render_blocks: List[RenderBlockDefinition] = field(default_factory=list)
    action_ids: List[str] = field(default_factory=lambda: ["entity.edit", "entity.color", "entity.resize", "entity.change_type", "entity.connect"])
    computed_metrics: List[ComputedMetricDefinition] = field(default_factory=list)
    extraction_hints: Dict[str, Any] = field(default_factory=dict)
    requires_source: bool = False
    plugin_id: Optional[str] = None
    visual_style: VisualStyleDefinition = field(default_factory=lambda: VisualStyleDefinition("#333333"))
    
    # NEW: Automated Triggers
    on_created_intents: List[str] = field(default_factory=list)
    on_updated_intents: List[str] = field(default_factory=list)
    # Ontology v2: old types stay registered (so unmigrated data renders) but leave the pickers.
    deprecated: bool = False
    alias_of: str = ""
    metric_profile: List[str] = field(default_factory=list)  # rollup badge keys the card shows
    source_counting: str = "none"  # "self" (shows a source chip), "rollup" (Sources badge) or "none"
    help: str = ""

    def own_field_keys(self) -> List[str]:
        return [f.key for f in self.fields] + list(self.default_properties)

    def build_default_properties(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        props = dict(self.default_properties)
        for field_def in self.fields:
            if field_def.key not in props and field_def.default is not None:
                props[field_def.key] = field_def.default
        if overrides:
            props.update(overrides)
        return props

    def build_default_state(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        state = dict(self.default_state)
        if overrides:
            state.update(overrides)
        return state


@dataclass
class RelationBlueprint:
    type_key: str
    display_name: str
    description: str = ""
    traits: List[RelationTrait] = field(default_factory=list)
    valid_source_types: List[str] = field(default_factory=lambda: ["*"])
    valid_target_types: List[str] = field(default_factory=lambda: ["*"])
    default_properties: Dict[str, Any] = field(default_factory=dict)
    default_state: Dict[str, Any] = field(default_factory=lambda: {"is_verified": True})
    fields: List[FieldDefinition] = field(default_factory=list)
    computed_effects: List[ComputedMetricDefinition] = field(default_factory=list)
    plugin_id: Optional[str] = None
    visual_style: VisualStyleDefinition = field(default_factory=VisualStyleDefinition)
    group: str = ""            # picker group: Evidence, Argument, Question, Structure, Citation, Time
    sentence: str = ""         # "{source} supports {target}"
    deprecated: bool = False
    alias_of: str = ""
    rollup: Any = None         # rollup_contract.RollupSpec, or None for the contract default
    help: str = ""

    def allows(self, source_type: str, target_type: str) -> bool:
        return _matches_type(source_type, self.valid_source_types) and _matches_type(target_type, self.valid_target_types)

    def build_default_properties(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        props = dict(self.default_properties)
        for field_def in self.fields:
            if field_def.key not in props and field_def.default is not None:
                props[field_def.key] = field_def.default
        if overrides:
            props.update(overrides)
        return props

    def build_default_state(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        state = dict(self.default_state)
        if overrides:
            state.update(overrides)
        return state

@dataclass(frozen=True)
class NodePreset:
    """A picker entry that creates an existing type with preset fields (Counterargument = Claim + role)."""
    key: str
    label: str
    entity_type: str
    properties: Dict[str, Any] = field(default_factory=dict)
    color: str = ""
    help: str = ""
    plugin_id: Optional[str] = None


@dataclass
class ViewBlueprint:
    type_key: str
    display_name: str
    description: str = ""
    layout_policy: str = "freeform"
    relation_traits: List[RelationTrait] = field(default_factory=list)
    query_policy: Dict[str, Any] = field(default_factory=dict)
    plugin_id: Optional[str] = None

def _matches_type(type_key: str, allowed: Iterable[str]) -> bool:
    allowed_set = set(allowed or [])
    return "*" in allowed_set or type_key in allowed_set
