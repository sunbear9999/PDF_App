"""The one canonical contract for evidence rollups and the badges that show them.

Every weight, channel and label used by the rollup engine (``rollups.py``) and by the
workspace card badges is defined here, so the two can never drift apart. Relation
blueprints may override a relation's spec by carrying a ``rollup`` attribute; until
then the defaults below apply. Plugins add counting edges by registering a spec with
``register_rollup_spec`` instead of writing metric code.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from core.models.ontology_model import RelationType

CHANNEL_FOR = "for"
CHANNEL_AGAINST = "against"
CHANNEL_CRITIQUE = "critique"
CHANNEL_REBUT = "rebut"          # weakens what the target (a counterargument) passes on
CHANNEL_ANSWER = "answer"        # Answers and Follow-up: question completeness
CHANNEL_SCOPE = "scope"          # an Assumption/condition the target depends on
CHANNEL_BLOCK = "block"          # an open gap or blocking question holding the target up
CHANNEL_SUPERSEDE = "supersede"  # the target is left out of rollups (toggle on the edge)
CHANNEL_OUTLINE = "outline"      # Synthesizes: ordered claims of a Section
CHANNEL_NONE = "none"


@dataclass(frozen=True)
class RollupSpec:
    """How one relation type contributes to the node it points at.

    ``polarity`` is +1 (for) or -1 (against). ``propagates`` lets the evidence that
    flows into the relation's source continue to its target (source -> target only).
    """
    channel: str = CHANNEL_NONE
    propagates: bool = False
    polarity: int = 0


NO_ROLLUP = RollupSpec()

_DEFAULT_SPECS: Dict[str, RollupSpec] = {
    RelationType.SUPPORTS.value: RollupSpec(CHANNEL_FOR, True, 1),
    RelationType.CONTRADICTS.value: RollupSpec(CHANNEL_AGAINST, True, -1),
    RelationType.REFUTES.value: RollupSpec(CHANNEL_AGAINST, True, -1),
    RelationType.IMPLIES.value: RollupSpec(CHANNEL_FOR, True, 1),
    RelationType.REASONS.value: RollupSpec(CHANNEL_FOR, True, 1),
    RelationType.CRITIQUES.value: RollupSpec(CHANNEL_CRITIQUE, False, -1),
    RelationType.REBUTS.value: RollupSpec(CHANNEL_REBUT, False, 0),
    RelationType.ANSWERS.value: RollupSpec(CHANNEL_ANSWER, False, 0),
    RelationType.FOLLOW_UP.value: RollupSpec(CHANNEL_ANSWER, False, 0),
    RelationType.SCOPES.value: RollupSpec(CHANNEL_SCOPE, False, 0),
    RelationType.BLOCKS.value: RollupSpec(CHANNEL_BLOCK, False, 0),
    RelationType.SUPERSEDES.value: RollupSpec(CHANNEL_SUPERSEDE, False, 0),
    RelationType.SYNTHESIZES.value: RollupSpec(CHANNEL_OUTLINE, False, 0),
}
# Channels that carry For/Against evidence through the main index.
EVIDENCE_CHANNELS = frozenset({CHANNEL_FOR, CHANNEL_AGAINST})

# A critique lowers confidence by this share of a full Against, by severity.
SEVERITY_WEIGHTS: Dict[str, float] = {"low": 0.25, "medium": 0.5, "high": 0.75}
DEFAULT_SEVERITY = "medium"
# Evidence inherited through an intermediate node keeps this share of its weight per hop.
INHERIT_DECAY = 0.5
MAX_DEPTH = 4
# How much an Answers edge counts, by its sufficiency (times its completeness).
SUFFICIENCY_FACTORS: Dict[str, float] = {"direct": 1.0, "partial": 1.0, "conditional": 0.8, "inconclusive": 0.0}
# A follow-up counts as resolved at or above this completeness.
RESOLVED_AT = 0.999
# Follow-up direction values (stored canonically: the source is the follow-up).
DIRECTION_SOURCE_FOLLOWS = "source_follows_target"
DIRECTION_TARGET_FOLLOWS = "target_follows_source"
DIRECTION_RELATED = "related"
# Confidence words shown on cards, highest threshold first; exact value goes in the tooltip.
CONFIDENCE_BANDS = ((0.7, "Strong"), (0.4, "Moderate"), (0.0, "Weak"))

# Corroboration is separate from strength: this many documents must support a claim before it may
# be suggested as settled, however strong the evidence from one of them is.
CORROBORATED_AT = 2
SETTLED_CONFIDENCE = 0.7

# Metric keys shared by the engine, the blueprints' render blocks and the badges.
METRIC_FOR = "supporting_evidence_count"
METRIC_AGAINST = "contradicting_evidence_count"
METRIC_AGAINST_LEGACY = "refuting_evidence_count"
METRIC_CRITIQUE = "critique_count"
METRIC_SOURCES = "unique_source_count"
METRIC_SUPPORTING_SOURCES = "supporting_source_count"  # documents with at least one For item
METRIC_CONFIDENCE = "computed_confidence"
METRIC_CONFIDENCE_BAND = "confidence_band"
METRIC_WEIGHT = "evidence_weight"
METRIC_BREAKDOWN = "source_breakdown"
METRIC_VIA = "via_summary"
METRIC_REBUTTALS = "rebuttal_count"
METRIC_STEELMANS = "steelman_count"
METRIC_ASSUMPTIONS = "assumption_count"
METRIC_UNVERIFIED = "unverified_assumptions"
METRIC_VIOLATED = "violated_assumptions"
METRIC_GAPS = "open_gaps"
METRIC_COMPLETENESS = "completeness_score"
METRIC_BLOCKING = "blocking_followups"
METRIC_FOLLOWUPS = "followups_resolved"
METRIC_ANSWER_CLAIMS = "answering_claims"
METRIC_ANSWER_EVIDENCE = "answering_evidence"
METRIC_SUPERSEDED_BY = "superseded_by"
METRIC_SUGGESTED_STATUS = "suggested_status"
METRIC_ASSUMPTION_STATUS = "computed_status"
METRIC_OUTLINE = "section_outline"
METRIC_USED_BY = "used_by_claims"
METRIC_CONTRIBUTORS = "contributors"  # {"for"|"against"|"critique"|"via": [node ids]} for Argument focus
METRIC_STALE = "stale_against"        # label of a connected benchmark with newer data

METRIC_LABELS: Dict[str, str] = {
    METRIC_FOR: "Supporting",
    METRIC_AGAINST: "Contradicting",
    METRIC_AGAINST_LEGACY: "Refuting",
    METRIC_CRITIQUE: "Critiques",
    METRIC_SOURCES: "Unique Sources",
    METRIC_SUPPORTING_SOURCES: "Supporting Sources",
    METRIC_CONFIDENCE: "Calculated Score",
    METRIC_WEIGHT: "Evidence Weight",
}
# Badge labels and theme colour roles, in display order.
BADGES = (
    (METRIC_FOR, "For", "badge_for"),
    (METRIC_AGAINST, "Against", "badge_against"),
    (METRIC_CRITIQUE, "Critiques", "badge_critique"),
    (METRIC_SOURCES, "Sources", "badge_neutral"),
)
# Extra badges for profiles beyond Claim (Question, Section, Assumption).
EXTRA_BADGES = (
    (METRIC_GAPS, "Gaps", "badge_gap"),
    (METRIC_ANSWER_CLAIMS, "Claims", "badge_neutral"),
    (METRIC_ANSWER_EVIDENCE, "Evidence", "badge_neutral"),
    (METRIC_USED_BY, "Used by", "badge_neutral"),
)
BADGE_FALLBACK_COLORS: Dict[str, str] = {
    "badge_for": "#859900", "badge_against": "#dc322f", "badge_critique": "#d33682",
    "badge_gap": "#cb4b16", "badge_neutral": "#586e75",
}

_PLUGIN_SPECS: Dict[str, RollupSpec] = {}


def register_rollup_spec(relation_type: str, spec: RollupSpec) -> None:
    _PLUGIN_SPECS[relation_type] = spec


def unregister_rollup_spec(relation_type: str) -> None:
    _PLUGIN_SPECS.pop(relation_type, None)


def spec_for(relation_type: str, blueprint=None) -> RollupSpec:
    spec = getattr(blueprint, "rollup", None) if blueprint is not None else None
    if isinstance(spec, RollupSpec):
        return spec
    return _PLUGIN_SPECS.get(relation_type) or _DEFAULT_SPECS.get(relation_type) or NO_ROLLUP


def sufficiency_factor(value: Optional[str]) -> float:
    return SUFFICIENCY_FACTORS.get(str(value or "direct").lower(), 1.0)


def severity_weight(value: Optional[str]) -> float:
    return SEVERITY_WEIGHTS.get(str(value or DEFAULT_SEVERITY).lower(), SEVERITY_WEIGHTS[DEFAULT_SEVERITY])


def confidence_band(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    for threshold, label in CONFIDENCE_BANDS:
        if number >= threshold:
            return label
    return CONFIDENCE_BANDS[-1][1]


# Named strengths some imported edges carry instead of numbers ("high" confidence).
NAMED_UNIT_VALUES: Dict[str, float] = {
    "none": 0.0, "very low": 0.1, "weak": 0.3, "low": 0.3, "moderate": 0.6, "medium": 0.6,
    "strong": 0.9, "high": 0.9, "very high": 1.0,
}


def as_unit(value, default: Optional[float] = 1.0) -> Optional[float]:
    """Read a 0..1 value tolerantly: numbers, numeric strings, percents and named levels.

    Returns ``default`` for blanks and unreadable values instead of raising.
    """
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip().lower()
        if text in NAMED_UNIT_VALUES:
            return NAMED_UNIT_VALUES[text]
        try:
            number = float(text[:-1]) / 100.0 if text.endswith("%") else float(text)
        except ValueError:
            return default
    if number != number:  # NaN
        return default
    return max(0.0, min(1.0, number))
