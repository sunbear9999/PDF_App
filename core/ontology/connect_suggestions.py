"""Smart connect: the ranked list of connection types for a pair of node types.

The table is data, not GUI code: plugins may add rules with ``add_rule``. A rule is
(source types, target types, relation types in order); "*" matches any type. The result is
every matching rule's relations in order, then every other valid, non-deprecated relation
by group and name, with plain Connection last. Only types the registry allows are returned.
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

from core.models.ontology_model import EntityType as E, RelationType as R
from core.ontology import type_groups as G

Rule = Tuple[Sequence[str], Sequence[str], Sequence[str]]

RULES: List[Rule] = [
    ([E.GAP.value], ["*"], [R.BLOCKS.value]),
    (["*"], [E.QUESTION.value], [R.ANSWERS.value]),
    ([E.QUESTION.value], [E.QUESTION.value], [R.FOLLOW_UP.value, R.BLOCKS.value]),
    ([E.QUESTION.value], ["*"], [R.BLOCKS.value]),
    ([E.ASSUMPTION.value], G.SCOPED, [R.SCOPES.value]),
    (["*"], [E.SECTION.value], [R.SYNTHESIZES.value]),
    (G.EVIDENCE_ITEMS, G.ARGUMENT_TARGETS, [R.SUPPORTS.value, R.CONTRADICTS.value, R.CRITIQUES.value]),
    (G.CLAIM_LIKE, G.CLAIM_LIKE, [R.SUPPORTS.value, R.CONTRADICTS.value, R.REBUTS.value, R.IMPLIES.value, R.CRITIQUES.value]),
    ([E.BENCHMARK.value], [E.BENCHMARK.value], [R.SUPERSEDES.value]),
    (G.EVIDENCE_ITEMS, G.EVIDENCE_ITEMS, [R.SUPERSEDES.value]),
    (G.MEASURES, G.MEASURED, [R.OPERATIONALIZES.value]),
    ([E.QUOTE.value, E.CLAIM.value, E.BENCHMARK.value], [E.SOURCE.value], [R.REFERENCES.value]),
    ([E.SOURCE.value, E.QUOTE.value, E.BENCHMARK.value], [E.PERSON_ORG.value], [R.AUTHORED_BY.value]),
    ([E.TIMELINE_EVENT.value], [E.TIMELINE_EVENT.value], [R.BEFORE_AFTER.value, R.CAUSES.value]),
]
_EXTRA_RULES: List[Rule] = []


def add_rule(sources: Sequence[str], targets: Sequence[str], relations: Sequence[str]) -> None:
    _EXTRA_RULES.append((list(sources), list(targets), list(relations)))


def _matches(value: str, allowed: Sequence[str]) -> bool:
    return "*" in allowed or value in allowed


def suggest(registry, source_type: str, target_type: str) -> List[str]:
    """Relation type keys for ``source_type -> target_type``, best first."""
    valid = {bp.type_key: bp for bp in registry.pickable_relations() if bp.allows(source_type, target_type)}
    ranked: List[str] = []
    for sources, targets, relations in _EXTRA_RULES + RULES:
        if _matches(source_type, sources) and _matches(target_type, targets):
            ranked.extend(key for key in relations if key in valid and key not in ranked)
    rest = sorted((bp for key, bp in valid.items() if key not in ranked and key != R.BASIC.value),
                  key=lambda bp: (bp.group or "~", bp.display_name))
    ranked.extend(bp.type_key for bp in rest)
    if R.BASIC.value in valid:
        ranked.append(R.BASIC.value)
    return ranked


def sentence(blueprint, source_label: str, target_label: str) -> str:
    template = getattr(blueprint, "sentence", "") or "{source} → " + blueprint.display_name.lower() + " → {target}"
    return template.format(source=source_label, target=target_label)
