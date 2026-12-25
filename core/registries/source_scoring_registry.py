"""Plugin-ready registry of the checks and indicators in a source evaluation.

A metric with ``max_points`` above zero counts towards the "document checks" percentage. One with
zero is an indicator: it reports a fact and its origin, and never raises or lowers the result.
"""
from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Dict, Iterable, List, Optional, Tuple, Type


@dataclass
class MetricResult:
    metric_id: str
    label: str
    points: int
    max_points: int
    reasoning: str
    db_used: Optional[str] = None       # the dataset and its date
    status: str = ""                    # see core.evaluation.source_checks


@dataclass
class SourceFacts:
    """What is known about the document being evaluated. ``data`` is a ``JournalData``."""

    pdf_path: str
    data: Any
    doi: str = ""
    journal: str = ""
    issns: Tuple[str, ...] = ()
    has_meta: bool = False
    has_references: bool = False
    citations: List[Dict] = field(default_factory=list)

    @cached_property
    def journal_match(self):
        return self.data.find_journal(self.journal, self.issns)


class BaseScoringMetric(ABC):
    """Implement ``assess``. Plugins written earlier implement ``compute``; its ``db_conn`` is now always None."""

    metric_id: str = ""
    label: str = ""
    description: str = ""
    max_points: int = 0
    plugin_id: Optional[str] = None

    def assess(self, facts: SourceFacts) -> MetricResult:
        return self.compute(facts.pdf_path, facts.doi or None, facts.journal or None, facts.has_meta,
                            facts.has_references, facts.citations, None)

    def compute(self, pdf_path: str, doi: Optional[str], journal: Optional[str], has_meta: bool,
                has_references: bool, extracted_citations: List[Dict], db_conn: Any) -> MetricResult:
        raise NotImplementedError("A scoring metric implements assess().")


@dataclass
class ScoringMetricDefinition:
    id: str
    label: str
    description: str
    metric_cls: Type[BaseScoringMetric]
    plugin_id: Optional[str] = None


class SourceScoringRegistry:
    def __init__(self) -> None:
        self._metrics: Dict[str, ScoringMetricDefinition] = {}

    def register(self, defn: ScoringMetricDefinition) -> None:
        self._metrics[defn.id] = defn

    def get(self, metric_id: str) -> Optional[ScoringMetricDefinition]:
        return self._metrics.get(metric_id)

    def all(self) -> Iterable[ScoringMetricDefinition]:
        return self._metrics.values()

    def remove_by_plugin(self, plugin_id: str) -> None:
        self._metrics = {mid: d for mid, d in self._metrics.items() if d.plugin_id != plugin_id}


def build_default_source_scoring_registry() -> SourceScoringRegistry:
    from core.evaluation.source_checks import BUILT_IN
    registry = SourceScoringRegistry()
    for metric in BUILT_IN:
        registry.register(ScoringMetricDefinition(metric.metric_id, metric.label, metric.description, metric))
    return registry
