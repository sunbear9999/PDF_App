"""Ontology v1 -> v2 type aliases, applied by the migration and at every read boundary.

``normalize_entity`` / ``normalize_relation`` are pure. They rewrite only the known legacy
types listed here; any other type (a plugin's, possibly not loaded yet) is returned
unchanged so it can never be destroyed by an early read. Fields the new type does not use
move to ``legacy_properties`` (the same bag ``type_conversion`` uses), so nothing is lost.
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

from core.models.ontology_model import EntityType, RelationType
from core.ontology import rollup_contract as C
from core.ontology.type_conversion import LEGACY_KEY, convert

V1_TYPE_KEY = "ontology_v1_type"
LEGACY_ENTITY_TYPES = {EntityType.COUNTERARGUMENT.value, EntityType.REASONING.value, EntityType.EVIDENCE.value}
LEGACY_RELATION_TYPES = {RelationType.REFUTES.value, RelationType.REASONS.value, "relation.attributed_to"}
EVIDENCE_STATUS_ROLE = {"supports": "supports", "refutes": "refutes", "mixed": "mixed", "unclear": "context"}
REASONING_ROLE = {"premise": "warrant", "warrant": "warrant", "interpretation": "warrant", "limitation": "limitation"}
RELATED_WORDS = {"related", "none", "no dependency", "independent", "unrelated"}


def _registry(registry):
    if registry is not None:
        return registry
    from core.ontology.registry import OntologyRegistry
    return OntologyRegistry()


def _legacy(props: Dict[str, Any]) -> Dict[str, Any]:
    bag = props.get(LEGACY_KEY)
    return dict(bag) if isinstance(bag, dict) else {}


def normalize_entity(entity_type: str, properties: Dict[str, Any], registry=None) -> Tuple[str, Dict[str, Any], bool]:
    if entity_type not in LEGACY_ENTITY_TYPES:
        return entity_type, properties, False
    registry = _registry(registry)
    props = dict(properties or {})
    color = props.get("color")
    if entity_type == EntityType.EVIDENCE.value:
        new_type, extra = EntityType.QUOTE.value, {"evidence_role": EVIDENCE_STATUS_ROLE.get(str(props.get("status") or "").lower(), "context")}
    elif entity_type == EntityType.COUNTERARGUMENT.value:
        new_type, extra = EntityType.CLAIM.value, {"argument_role": "counterargument", "stance": "con"}
    else:
        role = str(props.get("reasoning_role") or "premise").lower()
        if role == "assumption":
            new_type, extra = EntityType.ASSUMPTION.value, {"condition_text": props.get("text") or "", "status": "unverified"}
        else:
            new_type, extra = EntityType.CLAIM.value, {"argument_role": REASONING_ROLE.get(role, "warrant")}
    result, _legacy_bag, _dropped = convert(props, entity_type, new_type, registry)
    result.update(extra)
    if entity_type == EntityType.EVIDENCE.value:
        result["is_verbatim"] = False
        result.setdefault("exact_text", props.get("exact_text") or props.get("text") or "")
    if color and entity_type != EntityType.EVIDENCE.value:
        result["color"] = color  # the preset keeps its own colour
    bag = _legacy(result)
    bag[V1_TYPE_KEY] = entity_type
    if entity_type == EntityType.REASONING.value and "reasoning_role" in props:
        bag["reasoning_role"] = props["reasoning_role"]
        result.pop("reasoning_role", None)
    for key in ("status",) if entity_type == EntityType.EVIDENCE.value else ():
        if key in props:
            bag[key] = props[key]
    result[LEGACY_KEY] = bag
    return new_type, result, True


def _relation_defaults(registry, relation_type) -> Dict[str, Any]:
    blueprint = registry.get_relation_blueprint(relation_type)
    defaults = dict(blueprint.build_default_properties())
    defaults.setdefault("label", blueprint.display_name)
    defaults.setdefault("color", blueprint.visual_style.color)
    return defaults


def normalize_relation(relation_type: str, properties: Dict[str, Any], registry=None) -> Tuple[str, Dict[str, Any], bool]:
    props = dict(properties or {})
    if relation_type == RelationType.FOLLOW_UP.value:
        return _normalize_follow_up(props)
    if relation_type not in LEGACY_RELATION_TYPES:
        return relation_type, properties, False
    registry = _registry(registry)
    old_defaults = _relation_defaults(registry, relation_type)
    bag = _legacy(props)
    bag[V1_TYPE_KEY] = relation_type
    if relation_type == RelationType.REFUTES.value:
        new_type = RelationType.CONTRADICTS.value
        props["opposition_mode"] = "refutes"
    elif relation_type == RelationType.REASONS.value:
        new_type = RelationType.SUPPORTS.value
        props["polarity_role"] = "warrant"
        note = props.pop("reasoning_note", "")
        if note and not props.get("description"):
            props["description"] = note
        elif note:
            bag["reasoning_note"] = note
    else:
        new_type = RelationType.REFERENCES.value
        props["relation_role"] = "attribution"
        context = props.pop("context", "")
        if context and not props.get("citation_context"):
            props["citation_context"] = context
        elif context:
            bag["context"] = context
    new_defaults = _relation_defaults(registry, new_type)
    for key in ("label", "color", "line_style", "icon", "weight"):
        if key in props and props.get(key) == old_defaults.get(key):
            props[key] = new_defaults.get(key, props[key])
    for key, value in new_defaults.items():
        props.setdefault(key, value)
    props[LEGACY_KEY] = bag
    return new_type, props, True


def _normalize_follow_up(props: Dict[str, Any]) -> Tuple[str, Dict[str, Any], bool]:
    """Old free-text ``dependency`` becomes ``relation_direction``; unclear text is kept verbatim."""
    if "relation_direction" in props and "dependency" not in props:
        return RelationType.FOLLOW_UP.value, props, False
    text = str(props.pop("dependency", "") or "").strip()
    props.setdefault("relation_direction", C.DIRECTION_RELATED if text.lower() in RELATED_WORDS else C.DIRECTION_SOURCE_FOLLOWS)
    props.setdefault("blocks_parent_completion", False)
    if text and text.lower() not in RELATED_WORDS:
        bag = _legacy(props)
        bag["dependency"] = text
        props[LEGACY_KEY] = bag
    return RelationType.FOLLOW_UP.value, props, True
