"""Non-evidence rollup channels: rebuttal, scope, gaps, question completeness, supersedes, outlines.

Built once per analysis next to the evidence index (``rollups.RollupIndex``), from the same
relation list, in O(V+E). Every weight and key comes from ``rollup_contract``.

* **Rebuts** (mode ``rebut``) multiplies what its target passes on by ``1 - strength``;
  ``steelman`` only counts (a "fairly represented" chip).
* **Supersedes** leaves its target out of every rollup unless the edge's
  ``exclude_from_rollups`` is false.
* **Scopes** counts the target's assumptions; an assumption's status is computed from its own
  evidence (Against wins), falling back to the user's value.
* **Blocks** counts open gaps: an unresolved Gap, a Question below complete, or any other
  source not marked ``resolved``.
* **Question completeness**: ``own = 1 - prod(1 - c)`` over Answers, ``c = completeness x
  sufficiency``; ``final = min(own, mean(final of blocking follow-ups))``.
* **Synthesizes** orders a Section's claims.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from core.models.ontology_model import EntityType
from core.ontology import rollup_contract as C

CLAIM_LIKE = {EntityType.CLAIM.value, EntityType.FINDING.value, EntityType.COUNTERARGUMENT.value,
              EntityType.REASONING.value}
EVIDENCE_LIKE = {EntityType.QUOTE.value, EntityType.EVIDENCE.value, EntityType.BENCHMARK.value,
                 EntityType.CHART.value, EntityType.DATA_TABLE.value}


def _props(item) -> Dict[str, Any]:
    return dict(getattr(item, "properties", {}) or {})


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "resolved", "done"}
    return bool(value)


def _order(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("inf")


class ChannelIndex:
    def __init__(self, relations, get_entity, specs):
        """``specs`` is an iterable of (relation, RollupSpec) for every relation with a channel."""
        self.get_entity = get_entity
        self.incoming: Dict[str, Dict[str, List[Any]]] = defaultdict(lambda: defaultdict(list))
        self.outgoing_followups: Dict[str, List[Any]] = defaultdict(list)
        self.superseded: Dict[str, str] = {}
        for relation, spec in specs:
            self.incoming[relation.target_id][spec.channel].append(relation)
            if spec.channel == C.CHANNEL_ANSWER and relation.relation_type.endswith("follow_up"):
                self.outgoing_followups[relation.source_id].append(relation)
            if spec.channel == C.CHANNEL_SUPERSEDE and _props(relation).get("exclude_from_rollups", True) is not False:
                self.superseded.setdefault(relation.target_id, relation.source_id)
        self.evidence = None  # set by RollupIndex
        self._completeness: Dict[str, float] = {}

    # ----- weights used by the evidence index ---------------------------------------------------
    def rebut_factor(self, node_id: str) -> float:
        factor = 1.0
        for relation in self.incoming.get(node_id, {}).get(C.CHANNEL_REBUT, ()):
            if str(_props(relation).get("mode") or "rebut").lower() != "steelman" and not self.is_superseded(relation.source_id):
                factor *= 1.0 - C.as_unit(_props(relation).get("strength"), 1.0)
        return factor

    def is_superseded(self, node_id: str) -> bool:
        return node_id in self.superseded

    # ----- per-node facts -----------------------------------------------------------------------
    def rebuttals(self, node_id: str) -> Tuple[int, int]:
        rebut = steelman = 0
        for relation in self.incoming.get(node_id, {}).get(C.CHANNEL_REBUT, ()):
            if str(_props(relation).get("mode") or "rebut").lower() == "steelman":
                steelman += 1
            else:
                rebut += 1
        return rebut, steelman

    def assumption_status(self, entity) -> str:
        evidence, _critiques = self.evidence.entries(entity.id)
        support = sum(1 for item in evidence.values() if item.polarity > 0)
        against = sum(1 for item in evidence.values() if item.polarity < 0)
        if against and against >= support:
            return "violated"
        if support:
            return "supported"
        return str(_props(entity).get("status") or "unverified").lower()

    def scope(self, node_id: str) -> Dict[str, int]:
        counts = {C.METRIC_ASSUMPTIONS: 0, C.METRIC_UNVERIFIED: 0, C.METRIC_VIOLATED: 0}
        for relation in self.incoming.get(node_id, {}).get(C.CHANNEL_SCOPE, ()):
            source = self.get_entity(relation.source_id)
            if source is None or self.is_superseded(relation.source_id):
                continue
            counts[C.METRIC_ASSUMPTIONS] += 1
            status = self.assumption_status(source)
            if status == "violated":
                counts[C.METRIC_VIOLATED] += 1
            elif status != "supported":
                counts[C.METRIC_UNVERIFIED] += 1
        return counts

    def open_gaps(self, node_id: str) -> int:
        total = 0
        for relation in self.incoming.get(node_id, {}).get(C.CHANNEL_BLOCK, ()):
            source = self.get_entity(relation.source_id)
            if source is None or self.is_superseded(relation.source_id):
                continue
            if source.entity_type == EntityType.QUESTION.value:
                total += self.completeness(source.id) < C.RESOLVED_AT
            else:
                total += not _truthy(_props(source).get("resolved"))
        return total

    def followup_children(self, node_id: str) -> List[Tuple[str, bool]]:
        """(child question id, blocks parent) for a question's follow-ups, either stored direction."""
        children = []
        for relation in self.incoming.get(node_id, {}).get(C.CHANNEL_ANSWER, ()):
            props = _props(relation)
            if relation.relation_type.endswith("follow_up") and props.get("relation_direction", C.DIRECTION_SOURCE_FOLLOWS) == C.DIRECTION_SOURCE_FOLLOWS:
                children.append((relation.source_id, _truthy(props.get("blocks_parent_completion"))))
        for relation in self.outgoing_followups.get(node_id, ()):
            props = _props(relation)
            if props.get("relation_direction") == C.DIRECTION_TARGET_FOLLOWS:
                children.append((relation.target_id, _truthy(props.get("blocks_parent_completion"))))
        return children

    def _own_completeness(self, node_id: str) -> float:
        remaining = 1.0
        for relation in self.incoming.get(node_id, {}).get(C.CHANNEL_ANSWER, ()):
            if relation.relation_type.endswith("follow_up") or self.is_superseded(relation.source_id):
                continue
            props = _props(relation)
            remaining *= 1.0 - C.as_unit(props.get("completeness"), 1.0) * C.sufficiency_factor(props.get("sufficiency"))
        return 1.0 - remaining

    def completeness(self, node_id: str) -> float:
        """Iterative post-order with memo: deep follow-up chains never hit the recursion limit,
        and a cycle simply drops the edge that closes it."""
        memo = self._completeness
        if node_id in memo:
            return memo[node_id]
        stack, on_path = [(node_id, False)], set()
        while stack:
            current, expanded = stack.pop()
            if current in memo:
                continue
            blocking = [child for child, blocks in self.followup_children(current) if blocks]
            if not expanded:
                on_path.add(current)
                stack.append((current, True))
                stack.extend((child, False) for child in blocking if child not in memo and child not in on_path)
                continue
            own = self._own_completeness(current)
            scores = [memo[child] for child in blocking if child in memo]
            if scores:
                own = min(own, sum(scores) / len(scores))
            memo[current] = round(own, 3)
            on_path.discard(current)
        return memo[node_id]

    def question(self, entity) -> Dict[str, Any]:
        claims = evidence = 0
        sources = set()
        for relation in self.incoming.get(entity.id, {}).get(C.CHANNEL_ANSWER, ()):
            if relation.relation_type.endswith("follow_up"):
                continue
            source = self.get_entity(relation.source_id)
            if source is None or self.is_superseded(relation.source_id):
                continue
            claims += source.entity_type in CLAIM_LIKE
            evidence += source.entity_type in EVIDENCE_LIKE
            key = self.evidence.source_of(source)
            if key:
                sources.add(key)
            for item_id in self.evidence.entries(source.id)[0]:
                key = self.evidence.source_of(self.get_entity(item_id))
                if key:
                    sources.add(key)
        children = self.followup_children(entity.id)
        resolved = sum(1 for child, _ in children if self.completeness(child) >= C.RESOLVED_AT)
        return {
            C.METRIC_COMPLETENESS: self.completeness(entity.id),
            C.METRIC_BLOCKING: sum(1 for _, blocks in children if blocks),
            C.METRIC_FOLLOWUPS: f"{resolved}/{len(children)}" if children else "",
            C.METRIC_ANSWER_CLAIMS: claims,
            C.METRIC_ANSWER_EVIDENCE: evidence,
            C.METRIC_SOURCES: len(sources),
        }

    def outline(self, entity) -> List[Dict[str, Any]]:
        from core.ontology.rollups import node_label
        rows = []
        for relation in self.incoming.get(entity.id, {}).get(C.CHANNEL_OUTLINE, ()):
            source = self.get_entity(relation.source_id)
            if source is None:
                continue
            props = _props(relation)
            rows.append({"node_id": source.id, "label": node_label(source, 120), "order": props.get("order"),
                         "role_in_section": props.get("role_in_section") or "main_point"})
        rows.sort(key=lambda row: (_order(row["order"]), row["label"].lower()))
        return rows


def suggested_status(metrics: Dict[str, Any]) -> str:
    """A chip the user may accept; never written over their own ``epistemic_status``.

    "Settled" needs supporting evidence from several documents. Findings of one paper are not
    independent, and a document that only criticises or contradicts corroborates nothing.
    """
    support, against = metrics.get(C.METRIC_FOR, 0), metrics.get(C.METRIC_AGAINST, 0)
    if (against and against >= support) or metrics.get(C.METRIC_VIOLATED):
        return "contested"
    if not support and not against:
        return "draft"
    corroborated = metrics.get(C.METRIC_SUPPORTING_SOURCES, 0) >= C.CORROBORATED_AT
    if (metrics.get(C.METRIC_CONFIDENCE) or 0) >= C.SETTLED_CONFIDENCE and corroborated and not metrics.get(C.METRIC_GAPS):
        return "settled"
    return "supported"


def section_summary(channels: ChannelIndex, entity, summarize) -> Dict[str, Any]:
    """Counts for a Section from its synthesized claims; ``summarize(node)`` gives claim metrics."""
    outline = channels.outline(entity)
    sources, critiques, gaps = set(), 0, channels.open_gaps(entity.id)
    for row in outline:
        node = channels.get_entity(row["node_id"])
        metrics = summarize(node)
        sources.update((metrics.get(C.METRIC_BREAKDOWN) or {}).get("sources", {}).keys())
        gaps += metrics.get(C.METRIC_GAPS, 0)
        for critic_id in channels.evidence.entries(node.id)[1]:
            critiques += channels.rebuttals(critic_id)[0] == 0
    return {C.METRIC_OUTLINE: outline, C.METRIC_ANSWER_CLAIMS: len(outline), C.METRIC_SOURCES: len(sources),
            "unresolved_critiques": critiques, C.METRIC_GAPS: gaps}
