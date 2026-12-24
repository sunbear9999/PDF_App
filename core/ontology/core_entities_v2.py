"""Ontology v2 node types (Assumption, Benchmark, Section, Gap), presets and shared field sets."""
from __future__ import annotations

from typing import Any, Dict

from core.models.ontology_model import EntityType as E
from core.ontology import rollup_contract as C
from core.ontology.blueprints import FieldDefinition as F, NodePreset, RenderBlockDefinition as B, VisualStyleDefinition as S

CLAIM_BADGES = [key for key, _label, _role in C.BADGES]
# Provenance fields every source-backed node carries; filled by the app, shown read-only.
SOURCE_FIELDS = [
    F("source_id", "Source", "string", "", system=True),
    F("canonical_source_id", "Project source", "string", "", system=True),
    F("locator", "Location", "string", "", system=True),
    F("is_verbatim", "Exact words", "bool", True, system=True, help="Off when the text is a paraphrase."),
    F("context_window", "Context", "string", "", system=True),
]

PRESETS = [
    NodePreset("preset.counterargument", "Counterargument", E.CLAIM.value,
               {"argument_role": "counterargument", "stance": "con"}, "#9c3d54",
               "A Claim that argues against another; connect it with Contradicts."),
    NodePreset("preset.reasoning", "Reasoning", E.CLAIM.value, {"argument_role": "warrant"}, "#364fc7",
               "A Claim that bridges evidence and a conclusion; connect it with Supports."),
]


def benchmark_headline(props: Dict[str, Any]) -> str:
    """'87.2 % vs 81.0 (+6.2)'; empty when there is no value."""
    def number(value):
        try:
            return float(str(value).replace("%", "").strip())
        except (TypeError, ValueError):
            return None
    value, baseline = number(props.get("value")), number(props.get("baseline"))
    if value is None:
        return ""
    units = str(props.get("units") or "").strip()
    text = f"{value:g}{(' ' + units) if units else ''}"
    if baseline is not None:
        delta = value - baseline
        text += f" vs {baseline:g} ({delta:+.1f})"
    return text


def benchmark_is_better(props: Dict[str, Any]):
    """True/False when value beats baseline in the stated direction; None when unknown."""
    try:
        value, baseline = float(props.get("value")), float(props.get("baseline"))
    except (TypeError, ValueError):
        return None
    higher = props.get("higher_is_better", True) not in (False, "false", "False", 0)
    return value > baseline if higher else value < baseline


def register_v2_entities(entity, common_actions):
    entity(E.ASSUMPTION.value, "Assumption", "A condition a claim depends on (population, time, place, method, definition).",
           {"condition_text": "", "condition_type": "population", "status": "unverified"},
           fields=[F("condition_text", "Condition", "string", "", help="The condition, in one sentence."),
                   F("condition_type", "Kind", "string", "population", choices=["population", "time", "place", "method", "definition"], widget="dropdown"),
                   F("status", "Status", "string", "unverified", choices=["unverified", "supported", "violated"], widget="dropdown",
                     help="Computed from evidence connected to it when there is any.")],
           render_blocks=[B("body", "text", "properties.condition_text", "Condition"),
                          B("status", "chip", "metrics." + C.METRIC_ASSUMPTION_STATUS, "Status"),
                          B("for", "metric_badge", "metrics." + C.METRIC_FOR, "For"),
                          B("against", "metric_badge", "metrics." + C.METRIC_AGAINST, "Against")],
           metric_profile=[C.METRIC_FOR, C.METRIC_AGAINST], style=S("#b58900"))
    entity(E.BENCHMARK.value, "Benchmark", "One measured result, e.g. a score on a dataset, with its baseline.",
           {"metric": "", "value": "", "units": "", "baseline": "", "comparator": "", "higher_is_better": True,
            "dataset_cutoff": "", "image_ref": ""},
           fields=[F("metric", "Metric", "string", "", help="What was measured, e.g. accuracy on MMLU."),
                   F("value", "Value", "string", ""), F("units", "Units", "string", ""),
                   F("baseline", "Baseline", "string", "", help="The number it is compared with."),
                   F("comparator", "Compared with", "string", "", help="What the baseline is, e.g. GPT-3.5."),
                   F("higher_is_better", "Higher is better", "bool", True, widget="toggle"),
                   F("dataset_cutoff", "Data cut-off", "string", ""),
                   F("image_ref", "Image", "string", "", system=True), *SOURCE_FIELDS],
           render_blocks=[B("header", "header", "properties.metric", "Metric"),
                          B("headline", "headline", "properties", "Result"),
                          B("image", "image", "properties.image_ref", "Image"),
                          B("source", "chip", "source", "Source"),
                          B("superseded", "chip", "metrics." + C.METRIC_SUPERSEDED_BY, "Superseded by"),
                          B("stale", "chip", "metrics." + C.METRIC_STALE, "A connected benchmark has newer data")],
           actions=list(common_actions) + ["entity.jump_source"], metric_profile=[C.METRIC_SUPERSEDED_BY, C.METRIC_STALE],
           source_counting="self", style=S("#268bd2"))
    entity(E.SECTION.value, "Section", "A part of your paper; Synthesizes edges give its ordered outline.",
           {"title": "", "order": 1, "status": "outline", "target_words": 0},
           fields=[F("title", "Title", "string", ""), F("order", "Order", "float", 1),
                   F("status", "Status", "string", "outline", choices=["outline", "drafting", "revising", "done"], widget="dropdown"),
                   F("target_words", "Target words", "float", 0)],
           render_blocks=[B("header", "header", "properties.title", "Title"),
                          B("outline", "outline", "metrics." + C.METRIC_OUTLINE, "Outline"),
                          B("claims", "metric_badge", "metrics." + C.METRIC_ANSWER_CLAIMS, "Claims"),
                          B("sources", "metric_badge", "metrics." + C.METRIC_SOURCES, "Sources"),
                          B("critiques", "metric_badge", "metrics.unresolved_critiques", "Open critiques"),
                          B("gaps", "metric_badge", "metrics." + C.METRIC_GAPS, "Gaps")],
           metric_profile=[C.METRIC_OUTLINE, C.METRIC_ANSWER_CLAIMS, C.METRIC_SOURCES], style=S("#2aa198"))
    entity(E.GAP.value, "Open Gap", "Something missing: evidence, data, a check, or a conflict to settle.",
           {"description": "", "gap_kind": "missing_evidence", "priority": "normal", "resolved": False},
           fields=[F("description", "Description", "string", ""),
                   F("gap_kind", "Kind", "string", "missing_evidence",
                     choices=["missing_evidence", "missing_data", "needs_verification", "conflicting_sources"], widget="dropdown"),
                   F("priority", "Priority", "string", "normal", choices=["low", "normal", "high"], widget="dropdown"),
                   F("resolved", "Resolved", "bool", False, widget="toggle", help="A resolved gap stops blocking.")],
           render_blocks=[B("body", "text", "properties.description", "Gap"),
                          B("kind", "chip", "properties.gap_kind", "Kind"),
                          B("resolved", "chip", "properties.resolved", "Resolved")],
           style=S("#cb4b16"))
