"""Convert an entity's properties from one ontology type to another without losing data.

``convert`` is pure: text moves to the field the new type reads, keys only the old
type used are parked in ``legacy_properties`` (and come back on a later conversion),
the new type's defaults fill gaps, and derived values are dropped for recomputation.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

LEGACY_KEY = "legacy_properties"
# Provenance and identity travel with every node regardless of type.
ALWAYS_KEEP = {
    "text", "title", "name", "exact_text", "quote", "source_id", "canonical_source_id", "pdf_path",
    "source_path", "page", "page_num", "locator", "artifact_ref", "artifact_id", "is_verbatim",
    "context_window", "tags", "source_refs", "note_text", LEGACY_KEY,
}
# Derived by the workspace on every refresh.
DERIVED = {"computed_metrics", "computed_metric_labels", "graph_children", "_live_source_count"}
VERBATIM_TYPES = {"entity.quote", "entity.evidence"}


def _owned_keys(blueprint) -> set:
    keys = set(blueprint.default_properties or {})
    keys.update(field.key for field in blueprint.fields or [])
    return keys


def _has_provenance(props: Dict[str, Any]) -> bool:
    return bool(props.get("source_id") or props.get("pdf_path") or props.get("artifact_ref") or props.get("canonical_source_id"))


def convert(props: Dict[str, Any], from_type: str, to_type: str, registry) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    """Return (new_properties, legacy_bag, dropped_keys) for a type change."""
    old_bp = registry.get_entity_blueprint(from_type or "entity.text")
    new_bp = registry.get_entity_blueprint(to_type or "entity.text")
    result = {key: value for key, value in dict(props or {}).items() if key not in DERIVED}
    dropped = sorted(key for key in (props or {}) if key in DERIVED)
    legacy = dict(result.pop(LEGACY_KEY, None) or {})
    new_keys = _owned_keys(new_bp)

    for key in sorted(_owned_keys(old_bp) - new_keys - ALWAYS_KEEP):
        if key == "color" or key not in result:
            continue
        legacy[key] = result.pop(key)
    for key in sorted(new_keys & set(legacy)):
        result.setdefault(key, legacy.pop(key))

    old_color = (old_bp.default_properties or {}).get("color")
    if result.get("color") in (None, "", old_color):
        result.pop("color", None)

    text = (result.get("text") or "").strip()
    verbatim = (result.get("exact_text") or result.get("quote") or "").strip()
    if new_bp.type_key in VERBATIM_TYPES:
        if not verbatim and text:
            result["exact_text"] = text
            result["is_verbatim"] = False
        elif verbatim:
            result["exact_text"] = verbatim
            result.setdefault("is_verbatim", _has_provenance(result))
    elif not text and verbatim:
        result["text"] = verbatim

    result = new_bp.build_default_properties(result)
    if legacy:
        result[LEGACY_KEY] = legacy
    return result, legacy, dropped


def invalid_relations(edges, node_id: str, new_type: str, registry, type_of) -> List[Any]:
    """Edges touching ``node_id`` that the registry would refuse once the node has ``new_type``.

    ``type_of(other_node_id)`` returns the current type of the other endpoint.
    """
    bad = []
    for edge in edges:
        source, target = edge.source_id, edge.target_id
        if node_id not in (source, target):
            continue
        source_type = new_type if source == node_id else type_of(source)
        target_type = new_type if target == node_id else type_of(target)
        if not registry.validate_relation(edge.relation_type, source_type, target_type):
            bad.append(edge)
    return bad
