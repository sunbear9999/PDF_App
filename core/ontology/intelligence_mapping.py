"""Which ontology type an Intelligence record becomes on the workspace.

One table, so the Inbox, the entity picker, Send to Workspace and plugins agree. A type
not listed becomes Concept. Plugins add rows with ``register_entity_mapping``.
"""
from __future__ import annotations

from typing import Dict

from core.models.ontology_model import EntityType as E

ENTITY_TYPE_MAP: Dict[str, str] = {
    "PERSON": E.PERSON_ORG.value, "ORG": E.PERSON_ORG.value, "ORGANIZATION": E.PERSON_ORG.value,
    "NORP": E.PERSON_ORG.value, "LANGUAGE": E.LANGUAGE.value, "EVENT": E.TIMELINE_EVENT.value,
    "DATE": E.TIMELINE_EVENT.value, "METHOD": E.METHOD.value, "DATASET": E.DATA_TABLE.value,
    "WORK_OF_ART": E.SOURCE.value,
}
# Argument-unit role → Claim ``argument_role`` (None: not a claim, see ARGUMENT_TYPE_MAP).
ARGUMENT_ROLE_MAP: Dict[str, str] = {
    "claim": "claim", "thesis": "thesis", "conclusion": "thesis", "counterclaim": "counterargument",
    "reasoning": "warrant", "warrant": "warrant", "limitation": "limitation", "premise": "claim",
}
ARGUMENT_TYPE_MAP: Dict[str, str] = {"methodology": E.METHOD.value, "evidence": E.QUOTE.value,
                                     "finding": E.FINDING.value, "question": E.QUESTION.value}


def register_entity_mapping(intelligence_type: str, ontology_type: str) -> None:
    ENTITY_TYPE_MAP[str(intelligence_type).upper()] = ontology_type


def ontology_type_for(row: Dict) -> str:
    """Ontology type for an artifact row (entity, argument unit, claim or sentence)."""
    kind = row.get("artifact_type") or ""
    metadata = row.get("metadata") or {}
    if kind in {"argument_unit", "claim"}:
        role = str(metadata.get("argument_role") or metadata.get("class_label") or "claim").lower()
        return ARGUMENT_TYPE_MAP.get(role, E.CLAIM.value)
    if kind in {"sentence", "quote", "entity_mention"}:
        return E.QUOTE.value
    return ENTITY_TYPE_MAP.get(str(metadata.get("entity_type") or "").upper(), E.CONCEPT.value)


def argument_role_for(row: Dict) -> str:
    metadata = row.get("metadata") or {}
    role = str(metadata.get("argument_role") or metadata.get("class_label") or "claim").lower()
    return ARGUMENT_ROLE_MAP.get(role, "claim")
