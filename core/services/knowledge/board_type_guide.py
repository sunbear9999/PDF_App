"""The card and link types a model may use, as short lines built from the ontology registry.

Plugin types appear by themselves. Types that need a file (Source, Data/Table, Chart) are left out:
a model cannot supply the file. ``entity_key`` and ``relation_key`` read back what the model wrote,
including display names, presets (Counterargument) and common other wordings.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from core.models.ontology_model import EntityType as E
from core.models.ontology_model import RelationType as R
from core.services.knowledge.board_card_text import type_name

NEEDS_FILE = {E.SOURCE.value, E.DATA_TABLE.value, E.CHART.value}
# Judgements the app calculates or the user makes, and long duplicates of the card's own text.
NOT_FOR_MODEL = {"confidence", "strength", "epistemic_status", "resolved", "color"}
GUIDE_SKIPS = NOT_FOR_MODEL | {"title", "description", "condition_text", "claim_type", "scope_summary", "normalized_date",
                               "target_section", "target_words", "higher_is_better", "dataset_cutoff", "context"}
HIDDEN_RELATIONS = {R.SIMILAR_TO.value, R.DATA_FLOW.value}
DESCRIPTION_CHARS = 58
MEANINGS = {            # shorter than the registry's descriptions, which are written for the inspector
    E.TEXT.value: "anything else", E.QUESTION.value: "an open research question", E.FINDING.value: "a result or synthesis",
    E.CONCEPT.value: "a topic or idea", E.LANGUAGE.value: "a language", E.TIMELINE_EVENT.value: "something that happened",
    E.PERSON_ORG.value: "a person or organisation", E.METHOD.value: "a research method",
    E.ASSUMPTION.value: "a condition a claim depends on", E.BENCHMARK.value: "one measured result",
    E.SECTION.value: "a part of the paper", E.GAP.value: "missing evidence or data", E.CLAIM.value: "a statement to argue for",
}
RELATION_WORDS = {
    "related_to": R.BASIC.value, "relates_to": R.BASIC.value, "connected_to": R.BASIC.value, "connection": R.BASIC.value,
    "refutes": R.CONTRADICTS.value, "opposes": R.CONTRADICTS.value, "challenges": R.CONTRADICTS.value,
    "belongs_to": R.PART_OF.value, "is_part_of": R.PART_OF.value, "cites": R.REFERENCES.value,
    "leads_to": R.CAUSES.value, "measures": R.OPERATIONALIZES.value, "limits": R.SCOPES.value,
}
REVERSED_WORDS = {"supported_by": R.SUPPORTS.value, "is_supported_by": R.SUPPORTS.value, "answered_by": R.ANSWERS.value,
                  "contradicted_by": R.CONTRADICTS.value, "caused_by": R.CAUSES.value, "blocked_by": R.BLOCKS.value,
                  "includes": R.PART_OF.value, "contains": R.PART_OF.value}


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def model_fields(blueprint) -> List[Any]:
    """The fields of a type a model may set."""
    return [item for item in blueprint.fields if item.editable and not item.hidden and not item.system
            and item.key not in NOT_FOR_MODEL]


def card_types(registry) -> List[Any]:
    return [item for item in registry.pickable_entities() if item.type_key not in NEEDS_FILE]


def _field_text(item) -> str:
    choices = [str(choice) for choice in item.choices if choice not in (None, "")]
    return f"{item.key}={'/'.join(choices)}" if choices else item.key


def guide(registry) -> str:
    lines = []
    for item in card_types(registry):
        if item.type_key == E.QUOTE.value:
            continue                    # quotes have their own line format
        fields = [_field_text(f) for f in model_fields(item) if f.key not in GUIDE_SKIPS]
        meaning = MEANINGS.get(item.type_key) or item.description.split(".")[0].strip()[:DESCRIPTION_CHARS]
        lines.append(f"{type_name(item.type_key)}: {meaning}" + (f" ({'; '.join(fields)})" if fields else ""))
    links = [type_name(item.type_key) for item in registry.pickable_relations() if item.type_key not in HIDDEN_RELATIONS]
    return "Card types:\n" + "\n".join(lines) + "\nLink types: " + ", ".join(links)


def entity_key(registry, written: str) -> Tuple[Optional[str], Dict[str, Any]]:
    """(type key, preset fields) for a type name, or (None, {}) when there is no such card type."""
    slug = _slug(str(written or "").split("[")[0])
    slug = slug[len("entity_"):] if slug.startswith("entity_") else slug
    for item in card_types(registry):
        if slug in {_slug(type_name(item.type_key)), _slug(item.display_name)}:
            return item.type_key, {}
    for preset in registry.all_presets():
        if slug == _slug(preset.label):
            return preset.entity_type, dict(preset.properties)
    old = registry.entities.get(f"entity.{slug}")
    if old is not None and old.deprecated and old.alias_of:
        return old.alias_of, {}
    return None, {}


def relation_key(registry, written: str) -> Tuple[Optional[str], bool]:
    """(relation key, reversed) for a link name; (None, False) when it is not one the app knows."""
    slug = _slug(written)
    slug = slug[len("relation_"):] if slug.startswith("relation_") else slug
    for item in registry.pickable_relations():
        if slug in {_slug(type_name(item.type_key)), _slug(item.display_name)}:
            return item.type_key, False
    if slug in RELATION_WORDS:
        return RELATION_WORDS[slug], False
    return (REVERSED_WORDS[slug], True) if slug in REVERSED_WORDS else (None, False)


def valid_relation(registry, relation: str, source: str, target: str) -> Tuple[str, bool]:
    """A relation the registry allows for these types: as written, turned round, or a plain connection."""
    if registry.validate_relation(relation, source, target):
        return relation, False
    if registry.validate_relation(relation, target, source):
        return relation, True
    if relation == R.SUPPORTS.value and registry.validate_relation(R.ANSWERS.value, source, target):
        return R.ANSWERS.value, False
    return R.BASIC.value, False


def field_value(blueprint, name: str, value: Any) -> Tuple[Optional[str], Any]:
    """(field key, checked value) or (None, None) when the type has no such field or the value is not allowed."""
    slug, text = _slug(name), " ".join(str(value or "").split()).strip("\"' ")
    allowed = model_fields(blueprint)
    item = next((f for f in allowed if slug in {_slug(f.key), _slug(f.label)}), None)
    item = item or next((f for f in allowed if _slug(f.key).endswith("_" + slug)), None)
    if item is None or not text:
        return None, None
    if item.choices:
        match = next((choice for choice in item.choices if _slug(choice) == _slug(text) and choice), None)
        return (item.key, match) if match is not None else (None, None)
    if item.value_type == "bool":
        return item.key, text.lower() in {"true", "yes", "1"}
    if item.value_type in {"float", "int", "number"}:
        try:
            number = float(text)
        except ValueError:
            return None, None
        low = item.minimum if item.minimum is not None else number
        high = item.maximum if item.maximum is not None else number
        return item.key, min(max(number, low), high)
    return item.key, text
