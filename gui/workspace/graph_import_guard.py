"""Duplicate guard for graph imports: a record already on the board is reused, not copied.

A card matches when it has the same id, or carries the same Intelligence record
(``artifact_ref.artifact_id``). Matching entities take the existing card's id, and the
relations are rewritten to it, so "Send" twice never makes a second card. One pass over
the board, then lookups.
"""
from __future__ import annotations

from typing import Dict, List, Tuple


def _artifact_id(value) -> str:
    ref = (value or {}).get("artifact_ref") if isinstance(value, dict) else None
    return str((ref or {}).get("artifact_id") or "") if isinstance(ref, dict) else ""


def board_index(view) -> Dict[str, str]:
    """artifact id → node id for every card on the board that carries one."""
    index = {}
    for node_id, node in getattr(view, "nodes", {}).items():
        artifact = _artifact_id(getattr(node, "entity_properties", {}) or {})
        if artifact:
            index.setdefault(artifact, node_id)
    return index


def reuse_existing(view, entities: List[dict], relations: List[dict]) -> Tuple[List[dict], List[dict], List[str]]:
    """Returns (entities, relations, ids of entities already on the board)."""
    index, nodes = board_index(view), getattr(view, "nodes", {})
    renamed, existing, output = {}, [], []
    for entity in entities:
        if not isinstance(entity, dict):
            continue
        identity = str(entity.get("id") or entity.get("temp_id") or "")
        match = identity if identity in nodes else index.get(_artifact_id(entity), "")
        if match:
            existing.append(match)
            if match != identity:
                renamed[identity] = match
                entity = {**entity, "id": match}
        output.append(entity)
    if renamed:
        relations = [{**rel, "source": renamed.get(str(rel.get("source")), rel.get("source")),
                      "target": renamed.get(str(rel.get("target")), rel.get("target"))}
                     if isinstance(rel, dict) else rel for rel in relations]
    return output, relations, existing
