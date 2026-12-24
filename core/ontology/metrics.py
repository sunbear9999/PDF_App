"""Blueprint metric callbacks backed by the rollup engine, plus the legacy relation walker
(``_inherited_evidence_relations``) kept for plugins that still call it."""
from __future__ import annotations

from core.models.ontology_model import RelationType
from core.ontology import rollup_contract as C
from core.ontology.blueprints import RelationTrait


def _registry():
    from core.ontology.registry import OntologyRegistry
    return OntologyRegistry()

def _rollup(entity, relations, get_entity):
    from core.ontology.rollups import rollup_metrics
    return rollup_metrics(entity, relations, get_entity, _registry())


def _claim_support_count(entity, relations, get_entity):
    return _rollup(entity, relations, get_entity)[C.METRIC_FOR]


def _claim_contradiction_count(entity, relations, get_entity):
    return _rollup(entity, relations, get_entity)[C.METRIC_AGAINST]


def _claim_critique_count(entity, relations, get_entity):
    return _rollup(entity, relations, get_entity)[C.METRIC_CRITIQUE]


def _claim_unique_source_count(entity, relations, get_entity):
    return _rollup(entity, relations, get_entity)[C.METRIC_SOURCES]


def _claim_confidence(entity, relations, get_entity):
    return _rollup(entity, relations, get_entity)[C.METRIC_CONFIDENCE]


# Reasoning and Counterargument share the same rollup; names kept for plugins.
_inherited_support_count = _claim_support_count
_inherited_contradiction_count = _claim_contradiction_count
_inherited_unique_source_count = _claim_unique_source_count


def _claim_evidence_relations(entity, relations, get_entity, relation_types):
    return _inherited_evidence_relations(entity, relations, get_entity, relation_types)

def _inherited_evidence_relations(entity, relations, get_entity, relation_types, max_depth=4):
    """Return source-backed evidence flowing into an entity through evidentiary/hierarchical chains."""
    registry = _registry()
    relation_types = set(relation_types or [])
    evidence = {}

    def is_source_backed(item):
        if not item:
            return False
        try:
            if registry.get_entity_blueprint(item.entity_type).requires_source:
                return True
        except Exception:
            pass
        props = getattr(item, "properties", {}) or {}
        return bool(props.get("exact_text") or props.get("quote") or props.get("source_id") or props.get("pdf_path") or getattr(item, "origin_id", None))

    def relation_traits(rel):
        try:
            return set(registry.get_relation_blueprint(rel.relation_type).traits or [])
        except Exception:
            return set()

    def can_inherit_through(rel):
        traits = relation_traits(rel)
        return bool(traits.intersection({RelationTrait.HIERARCHICAL, RelationTrait.EVIDENTIARY, RelationTrait.SEMANTIC}))

    def visit(target_id, depth, seen):
        if depth > max_depth or target_id in seen:
            return
        seen = seen | {target_id}
        for rel in relations:
            if rel.target_id != target_id:
                continue
            source = get_entity(rel.source_id)
            if not source:
                continue
            if rel.relation_type in relation_types and is_source_backed(source):
                evidence.setdefault(source.id, rel)
                continue
            if can_inherit_through(rel):
                visit(rel.source_id, depth + 1, seen)

    visit(entity.id, 0, set())
    return list(evidence.values())

def _relation_strength(rel, evidence=None):
    try:
        rel_strength = float(rel.properties.get("strength", rel.properties.get("confidence", 1.0)) or 0.0)
        evidence_strength = float((evidence.properties if evidence else {}).get("strength", 1.0) or 0.0)
        return max(0.0, min(1.0, rel_strength * evidence_strength))
    except Exception:
        return 0.0

def _source_cited_count(entity, relations, get_entity):
    return sum(1 for rel in relations if rel.source_id == entity.id and rel.relation_type == RelationType.REFERENCES.value)

def _source_in_text_count(entity, relations, get_entity):
    return sum(1 for rel in relations if rel.target_id == entity.id and rel.relation_type == "relation.attributed_to")

def _source_most_cited(entity, relations, get_entity):
    citations = {}
    for rel in relations:
        if rel.source_id == entity.id and rel.relation_type == RelationType.REFERENCES.value:
            citations[rel.target_id] = citations.get(rel.target_id, 0) + 1
    if not citations: return "None"
    top_target = max(citations, key=citations.get)
    target_entity = get_entity(top_target)
    return target_entity.properties.get("title", top_target) if target_entity else top_target
