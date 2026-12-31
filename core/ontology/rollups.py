"""Evidence rollups: one indexed pass, polarity-aware, source -> target only.

Rules (all weights come from ``rollup_contract``):

* An edge whose spec has a channel contributes its source node to its target.
* If the source node itself has evidence flowing into it and the edge propagates,
  that evidence passes through instead, with polarity multiplied by the edge's
  polarity and weight decayed per hop. A counterargument X that contradicts claim C
  therefore turns X's supporters into Against on C (``via`` X), and X's own
  contradictors into For on C. Nothing ever flows from C back to X, because rollups
  only follow edge direction.
* A source node with no evidence of its own counts as one item itself.
* Each evidence node counts once per target; the strongest path wins.
* Cards of one document count as one source however they record it (``source_identity``).
* Critiques form their own channel, weighted by severity, and are not Against.
"""
from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.models.ontology_model import EntityType
from core.ontology import rollup_contract as C
from core.ontology.rollup_channels import ChannelIndex, section_summary, suggested_status
from core.ontology.source_identity import path_aliases, source_key


@dataclass(frozen=True)
class EvidenceEntry:
    node_id: str
    polarity: int
    weight: float
    depth: int
    via: Optional[str] = None


def _better(new: EvidenceEntry, old: Optional[EvidenceEntry]) -> bool:
    if old is None:
        return True
    return (new.weight, -new.depth) > (old.weight, -old.depth)


def _props(entity) -> Dict[str, Any]:
    return dict(getattr(entity, "properties", {}) or {})


def node_strength(entity) -> float:
    return C.as_unit(_props(entity).get("strength"), 1.0)


def relation_weight(relation) -> float:
    props = dict(getattr(relation, "properties", {}) or {})
    return C.as_unit(props.get("strength"), 1.0) * C.as_unit(props.get("confidence"), 1.0)


def critique_weight(relation) -> float:
    props = dict(getattr(relation, "properties", {}) or {})
    return C.severity_weight(props.get("severity")) * C.as_unit(props.get("confidence"), 1.0)


def source_label(entity) -> str:
    props = _props(entity)
    for value in (props.get("source_title"), props.get("pdf_path"), props.get("source_path"), props.get("source_id")):
        if value:
            return os.path.basename(str(value)) or str(value)
    return "Unknown source"


def node_label(entity, limit: int = 60) -> str:
    props = _props(entity)
    text = str(props.get("title") or props.get("text") or props.get("name") or props.get("exact_text")
               or props.get("metric") or props.get("condition_text") or props.get("description") or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


class RollupIndex:
    """Incoming-edge index built once per analysis; per-node results are memoised."""

    def __init__(self, relations, get_entity: Callable[[str], Optional[Any]], registry=None):
        self.get_entity = get_entity
        self.incoming: Dict[str, List[Tuple[Any, C.RollupSpec]]] = defaultdict(list)
        relations = list(relations)
        channel_specs, endpoints = [], {}
        for relation in relations:
            endpoints[relation.source_id] = endpoints[relation.target_id] = True
            blueprint = None
            if registry is not None:
                try:
                    blueprint = registry.get_relation_blueprint(relation.relation_type)
                except Exception:
                    blueprint = None
            spec = C.spec_for(relation.relation_type, blueprint)
            if spec.channel == C.CHANNEL_NONE or relation.source_id == relation.target_id:
                continue
            if spec.channel in C.EVIDENCE_CHANNELS or spec.channel == C.CHANNEL_CRITIQUE:
                self.incoming[relation.target_id].append((relation, spec))
            else:
                channel_specs.append((relation, spec))
        self.source_aliases = path_aliases(get_entity(node_id) for node_id in endpoints)
        self.channels = ChannelIndex(relations, get_entity, channel_specs)
        self.channels.evidence = self
        self.neighbours: Dict[str, List[str]] = defaultdict(list)  # benchmark <-> benchmark, for "Stale"
        for relation in relations:
            if relation.source_id != relation.target_id and _is_benchmark(get_entity(relation.source_id)) \
                    and _is_benchmark(get_entity(relation.target_id)):
                self.neighbours[relation.source_id].append(relation.target_id)
                self.neighbours[relation.target_id].append(relation.source_id)
        self._memo: Dict[str, Tuple[Dict[str, EvidenceEntry], Dict[str, float]]] = {}
        self._summaries: Dict[str, Dict[str, Any]] = {}

    def source_of(self, entity) -> Optional[str]:
        """The one key of the document ``entity`` comes from, the same for every card of this graph."""
        return source_key(entity, self.source_aliases) if entity is not None else None

    def entries(self, node_id: str, stack: Tuple[str, ...] = ()):
        """Return ({evidence_id: entry}, {critic_id: weight}) flowing into ``node_id``."""
        if node_id in self._memo:
            return self._memo[node_id]
        evidence: Dict[str, EvidenceEntry] = {}
        critiques: Dict[str, float] = {}
        path = stack + (node_id,)
        for relation, spec in self.incoming.get(node_id, ()):
            source_id = relation.source_id
            source = self.get_entity(source_id)
            if source is None or source_id in path or self.channels.is_superseded(source_id):
                continue
            if spec.channel == C.CHANNEL_CRITIQUE:
                critiques[source_id] = max(critiques.get(source_id, 0.0), critique_weight(relation))
                continue
            weight = relation_weight(relation) * node_strength(source)
            rebut = self.channels.rebut_factor(source_id)  # weakens what the source itself argues
            inherited = {}
            if spec.propagates and len(path) < C.MAX_DEPTH:
                inherited = self.entries(source_id, path)[0]
            inherited = {key: item for key, item in inherited.items() if key not in path}
            if inherited:
                for key, item in inherited.items():
                    factor = rebut if item.polarity > 0 else 1.0  # its contradictors are not rebutted
                    candidate = EvidenceEntry(key, spec.polarity * item.polarity, item.weight * weight * factor * C.INHERIT_DECAY,
                                              item.depth + 1, item.via or source_id)
                    if _better(candidate, evidence.get(key)):
                        evidence[key] = candidate
            else:
                candidate = EvidenceEntry(source_id, spec.polarity, weight * rebut, 1, None)
                if _better(candidate, evidence.get(source_id)):
                    evidence[source_id] = candidate
        result = (evidence, critiques)
        if not stack:
            self._memo[node_id] = result
        else:
            self._memo.setdefault(node_id, result)
        return result

    def summarize(self, entity) -> Dict[str, Any]:
        if entity.id in self._summaries:
            return self._summaries[entity.id]
        metrics = self._evidence_summary(entity)
        channels = self.channels
        metrics[C.METRIC_REBUTTALS], metrics[C.METRIC_STEELMANS] = channels.rebuttals(entity.id)
        metrics.update(channels.scope(entity.id))
        metrics[C.METRIC_GAPS] = channels.open_gaps(entity.id)
        superseder = channels.superseded.get(entity.id)
        newer = self.get_entity(superseder) if superseder else None
        metrics[C.METRIC_SUPERSEDED_BY] = (node_label(newer) or "a newer item") if newer is not None else ""
        kind = getattr(entity, "entity_type", "")
        if kind == EntityType.QUESTION.value:
            metrics.update(channels.question(entity))
        elif kind == EntityType.ASSUMPTION.value:
            metrics[C.METRIC_ASSUMPTION_STATUS] = channels.assumption_status(entity)
        elif kind == EntityType.SECTION.value:
            metrics.update(section_summary(channels, entity, self.summarize))
        elif kind == EntityType.BENCHMARK.value:
            metrics[C.METRIC_STALE] = self._stale_against(entity)
        metrics[C.METRIC_SUGGESTED_STATUS] = suggested_status(metrics) if kind in (EntityType.CLAIM.value, EntityType.COUNTERARGUMENT.value) else ""
        self._summaries[entity.id] = metrics
        return metrics

    def _evidence_summary(self, entity) -> Dict[str, Any]:
        evidence, critiques = self.entries(entity.id)
        support = [item for item in evidence.values() if item.polarity > 0]
        against = [item for item in evidence.values() if item.polarity < 0]
        breakdown: Dict[str, Dict[str, Any]] = {}
        unlinked = {"for": 0, "against": 0, "critique": 0}

        def tally(node_id: str, bucket: str):
            item = self.get_entity(node_id)
            key = self.source_of(item)
            if key is None:
                unlinked[bucket] += 1
                return
            row = breakdown.setdefault(key, {"label": source_label(item), "for": 0, "against": 0, "critique": 0})
            row[bucket] += 1

        for item in support:
            tally(item.node_id, "for")
        for item in against:
            tally(item.node_id, "against")
        for critic_id in critiques:
            tally(critic_id, "critique")

        via: Dict[str, Dict[str, Any]] = {}
        for item in evidence.values():
            if item.via:
                row = via.setdefault(item.via, {"node_id": item.via, "label": node_label(self.get_entity(item.via)), "for": 0, "against": 0})
                row["for" if item.polarity > 0 else "against"] += 1

        confidence = _confidence(entity, [i.weight for i in support], [i.weight for i in against],
                                 list(critiques.values()), len(breakdown))
        return {
            C.METRIC_FOR: len(support),
            C.METRIC_AGAINST: len(against),
            C.METRIC_AGAINST_LEGACY: len(against),
            C.METRIC_CRITIQUE: len(critiques),
            C.METRIC_SOURCES: len(breakdown),
            C.METRIC_SUPPORTING_SOURCES: sum(1 for row in breakdown.values() if row["for"]),
            C.METRIC_WEIGHT: round(sum(i.weight for i in support) - sum(i.weight for i in against)
                                   - sum(critiques.values()), 2),
            C.METRIC_CONFIDENCE: confidence,
            C.METRIC_CONFIDENCE_BAND: C.confidence_band(confidence),
            C.METRIC_BREAKDOWN: {"sources": breakdown, "unlinked": unlinked},
            C.METRIC_VIA: sorted(via.values(), key=lambda row: -(row["for"] + row["against"])),
            # Strongest first (then by id, so the order is stable): the outline export cites the first.
            C.METRIC_CONTRIBUTORS: {"for": [i.node_id for i in sorted(support, key=lambda i: (-i.weight, i.depth, i.node_id))],
                                    "against": [i.node_id for i in sorted(against, key=lambda i: (-i.weight, i.depth, i.node_id))],
                                    "critique": sorted(critiques), "via": sorted(via)},
        }

    def _stale_against(self, entity) -> str:
        """The label of a connected benchmark whose data cut-off is newer than this one's."""
        own = cutoff_key(_props(entity).get("dataset_cutoff"))
        if own is None:
            return ""
        newest, label = own, ""
        for other_id in self.neighbours.get(entity.id, ()):
            other = self.get_entity(other_id)
            key = cutoff_key(_props(other).get("dataset_cutoff"))
            if key is not None and key > newest:
                newest = key
                label = f"{node_label(other, 40)} ({_props(other).get('dataset_cutoff')})"
        return label


def _is_benchmark(entity) -> bool:
    return getattr(entity, "entity_type", "") == EntityType.BENCHMARK.value


def cutoff_key(value) -> Optional[Tuple[int, ...]]:
    """``2023``, ``2023-04`` or ``2023-04-30`` as a comparable tuple; None when unreadable."""
    parts = [part for part in str(value or "").strip().replace("/", "-").replace(".", "-").split("-") if part]
    if not parts or not all(part.isdigit() for part in parts) or len(parts[0]) != 4:
        return None
    parts = parts[:3]
    return tuple(int(part) for part in parts) + (0,) * (3 - len(parts))


def _noisy_or(scores: List[float]) -> float:
    remaining = 1.0
    for score in scores:
        remaining *= 1.0 - max(0.0, min(1.0, score))
    return 1.0 - remaining


def _confidence(entity, support: List[float], against: List[float], critiques: List[float], source_count: int) -> float:
    if not support and not against and not critiques:
        return C.as_unit(_props(entity).get("confidence"), 0.0)
    contradiction = _noisy_or(against + critiques)
    penalty_scores = len(against) + len(critiques)
    source_bonus = min(0.2, 0.045 * max(0, source_count - 1))
    volume_bonus = min(0.15, 0.025 * max(0, len(support) - 1))
    penalty = contradiction * (0.55 + min(0.25, 0.05 * max(0, penalty_scores - 1)))
    return round(max(0.0, min(1.0, _noisy_or(support) + source_bonus + volume_bonus - penalty)), 3)


_CACHE: Dict[str, Any] = {"relations": None, "get_entity": None, "size": -1, "index": None}


def index_for(relations, get_entity, registry=None) -> RollupIndex:
    """Reuse one index while the same relation list is analysed node by node."""
    if (_CACHE["relations"] is relations and _CACHE["get_entity"] == get_entity
            and _CACHE["size"] == len(relations)):
        return _CACHE["index"]
    index = RollupIndex(relations, get_entity, registry)
    _CACHE.update(relations=relations, get_entity=get_entity, size=len(relations), index=index)
    return index


def clear_cache() -> None:
    _CACHE.update(relations=None, get_entity=None, size=-1, index=None)


def rollup_metrics(entity, relations, get_entity, registry=None) -> Dict[str, Any]:
    if not isinstance(relations, list):
        relations = list(relations)
        return RollupIndex(relations, get_entity, registry).summarize(entity)
    return index_for(relations, get_entity, registry).summarize(entity)
