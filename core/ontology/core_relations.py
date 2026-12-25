"""Core relation types, views and class-based plugins registered into the OntologyRegistry.

Each relation carries a picker ``group``, a plain ``sentence`` ("{source} supports {target}")
and a one-line ``help``. Rollup behaviour comes from ``rollup_contract`` (its default specs, or
a ``rollup`` on the blueprint). Old v1 types stay registered as ``deprecated`` aliases so data
that was never migrated still renders; pickers hide them.
"""
from __future__ import annotations

from core.models.ontology_model import EntityType as E, RelationType as R, ViewType
from core.ontology import type_groups as G
from core.ontology.blueprints import FieldDefinition as F, RelationBlueprint, RelationTrait as T, ViewBlueprint, VisualStyleDefinition as S
from core.ontology.plugins import (
    ClaimNodePlugin, ContradictsEdgePlugin, EvidenceNodePlugin, ImpliesEdgePlugin,
    RefutesEdgePlugin, SupportsEdgePlugin,
)

UNIT = dict(minimum=0.0, maximum=1.0, widget="slider")
STRENGTH = F("strength", "Strength", "float", 1.0, help="How strongly the source bears on the target.", **UNIT)
CONFIDENCE = F("confidence", "Confidence", "float", 1.0, help="How sure you are this link is right.", **UNIT)
NOTE = F("reasoning_note", "Reasoning Note", "string", "")

# (type, name, group, sentence, help, traits, sources, targets, props, fields, style, deprecated alias)
RELATIONS = [
    (R.BASIC.value, "Connection", "Structure", "{source} is connected to {target}", "A plain link with no counting.",
     [], ["*"], ["*"], {}, [], S("#888888", "solid", "", 2), ""),
    (R.CRITIQUES.value, "Critiques", "Argument", "{source} critiques {target}",
     "Its own badge; lowers confidence by severity (low 0.25, medium 0.5, high 0.75) but is not Against.",
     [T.EVIDENTIARY], G.EVIDENCE_SOURCES + [E.SOURCE.value], G.CRITIQUE_TARGETS, {"severity": "medium"},
     [F("critique_axis", "Axis", "string", "methodology", choices=["methodology", "sample_bias", "scope_mismatch", "stale_data", "framing"], widget="dropdown"),
      F("severity", "Severity", "string", "medium", choices=["low", "medium", "high"], widget="dropdown"), CONFIDENCE],
     S("#c2255c", "dashdot", "!", 2), ""),
    (R.REBUTS.value, "Rebuts", "Argument", "{source} rebuts {target}",
     "Answers a counterargument: what it passes on is reduced by the rebuttal's strength. Steelman only marks it fairly put.",
     [T.EVIDENTIARY], G.EVIDENCE_SOURCES, G.CLAIM_LIKE, {"mode": "rebut", "strength": 1.0},
     [F("mode", "Mode", "string", "rebut", choices=["rebut", "steelman"], widget="dropdown"), STRENGTH],
     S("#268bd2", "solid", "reset", 2), ""),
    (R.IMPLIES.value, None, "Argument", "{source} implies {target}", "", None, None, None, None, None, None, ""),
    (R.DERIVED_FROM.value, "Derived From", "Argument", "{source} is derived from {target}", "Records where an idea came from; no counting.",
     [T.HIERARCHICAL, T.EVIDENTIARY], G.CLAIM_LIKE + [E.TIMELINE_EVENT.value, E.METHOD.value, E.DATA_TABLE.value, E.BENCHMARK.value, E.CHART.value],
     [E.QUOTE.value, E.EVIDENCE.value, E.SOURCE.value, E.DATA_TABLE.value, E.BENCHMARK.value], {"reasoning_note": ""}, [NOTE],
     S("#0b7285", "dot", "undo", 2), ""),
    (R.ANSWERS.value, "Answers", "Question", "{source} answers {target}",
     "Adds to the question's completeness: completeness × sufficiency.", [T.HIERARCHICAL], G.ANSWER_SOURCES, [E.QUESTION.value],
     {"completeness": 1.0, "sufficiency": "direct"},
     [F("completeness", "Completeness", "float", 1.0, help="How much of the question this answers.", **UNIT),
      F("sufficiency", "Sufficiency", "string", "direct", choices=["direct", "partial", "conditional", "inconclusive"], widget="dropdown")],
     S("#099268", "solid", "check", 2), ""),
    (R.FOLLOW_UP.value, "Follow-up", "Question", "{source} is a follow-up to {target}",
     "Stored with the follow-up as the source. A blocking follow-up caps its parent's completeness.",
     [T.HIERARCHICAL], [E.QUESTION.value], [E.QUESTION.value],
     {"priority": "normal", "relation_direction": "source_follows_target", "blocks_parent_completion": False},
     [F("relation_direction", "Direction", "string", "source_follows_target",
        choices=["source_follows_target", "target_follows_source", "related"], widget="sentence_choice"),
      F("blocks_parent_completion", "Must be answered before the parent counts as complete", "bool", False, widget="toggle"),
      F("priority", "Priority", "string", "normal", choices=["low", "normal", "high"], widget="dropdown")],
     S("#fab005", "dash", "?", 2), ""),
    (R.SCOPES.value, "Scopes", "Argument", "{source} scopes {target}", "The target only holds under this condition.",
     [T.SEMANTIC], [E.ASSUMPTION.value, E.CLAIM.value, E.TEXT.value], G.SCOPED, {"condition_type": "population"},
     [F("condition_type", "Condition", "string", "population", choices=["population", "time", "place", "method", "definition"], widget="dropdown")],
     S("#b58900", "dot", "⊢", 2), ""),
    (R.BLOCKS.value, "Blocks", "Question", "{source} blocks {target}", "An open gap or unanswered question holding the target up.",
     [T.HIERARCHICAL], G.BLOCKERS, G.BLOCKED, {}, [], S("#cb4b16", "dash", "blocked", 2), ""),
    (R.SUPERSEDES.value, "Supersedes", "Evidence", "{source} supersedes {target}", "The target is newer-replaced; it leaves every count.",
     [T.TEMPORAL], G.VERSIONED, G.VERSIONED, {"reason": "newer_data", "exclude_from_rollups": True},
     [F("reason", "Reason", "string", "newer_data", choices=["newer_data", "correction", "retraction"], widget="dropdown"),
      F("exclude_from_rollups", "Leave the replaced item out of counts", "bool", True, widget="toggle")],
     S("#6c71c4", "dash", "then", 2), ""),
    (R.SYNTHESIZES.value, "Synthesizes", "Structure", "{source} goes into section {target}", "Orders a Section's outline.",
     [T.HIERARCHICAL], G.SYNTHESIZED, [E.SECTION.value], {"order": 1, "role_in_section": "main_point"},
     [F("order", "Order", "float", 1, help="Position in the section outline."),
      F("role_in_section", "Role", "string", "main_point", choices=["main_point", "background", "evidence", "counterpoint"], widget="dropdown")],
     S("#2aa198", "solid", "§", 2), ""),
    (R.OPERATIONALIZES.value, "Operationalizes", "Structure", "{source} measures {target}", "How an idea is measured; no counting.",
     [T.SEMANTIC], G.MEASURES, G.MEASURED, {}, [F("measure_description", "Measure", "string", ""), F("validity_concern", "Validity concern", "string", "")],
     S("#859900", "dot", "balance", 2), ""),
    (R.PART_OF.value, "Part Of", "Structure", "{source} is part of {target}", "", [T.HIERARCHICAL], ["*"], ["*"], {"weight": 1.0}, [], S("#868e96", "dot", "subgroup", 2), ""),
    (R.DATA_FLOW.value, "Data Flow", "Structure", "{source} feeds {target}", "", [T.SEMANTIC], [E.DATA_TABLE.value], [E.CHART.value], {"reactive": True}, [], S("#14b8a6", "solid", "↦", 3), ""),
    (R.REFERENCES.value, "References", "Citation", "{source} references {target}", "A citation or attribution; no counting.",
     [T.CITATIONAL], [E.QUOTE.value, E.EVIDENCE.value, E.CLAIM.value, E.FINDING.value, E.SOURCE.value, E.PERSON_ORG.value, E.TEXT.value, E.BENCHMARK.value],
     [E.SOURCE.value, E.QUOTE.value, E.EVIDENCE.value, E.PERSON_ORG.value], {"citation_context": "", "relation_role": "citation"},
     [F("relation_role", "Kind", "string", "citation", choices=["citation", "attribution"], widget="dropdown"),
      F("citation_context", "Citation Context", "string", ""), CONFIDENCE],
     S("#6741d9", "dash", "external", 2), ""),
    (R.AUTHORED_BY.value, "Authored By", "Citation", "{source} was written by {target}", "",
     [T.AUTHORSHIP], [E.SOURCE.value, E.QUOTE.value, E.EVIDENCE.value, E.BENCHMARK.value], [E.PERSON_ORG.value], {"role": "author"},
     [F("role", "Role", "string", "author", choices=["author", "editor", "translator", "contributor"], widget="dropdown")], S("#7950f2", "solid", "edit", 2), ""),
    (R.SIMILAR_TO.value, "Similar To", "Structure", "{source} is similar to {target}", "A suggested link, drawn faint and dashed.",
     [T.SEMANTIC], ["*"], ["*"], {"similarity_score": 0.0}, [F("similarity_score", "Similarity", "float", 0.0, **UNIT)], S("#12b886", "dot", "≈", 2), ""),
    (R.CAUSES.value, "Causes", "Time", "{source} causes {target}", "",
     [T.CAUSAL], [E.TIMELINE_EVENT.value, E.CLAIM.value, E.FINDING.value], [E.TIMELINE_EVENT.value, E.CLAIM.value, E.FINDING.value],
     {"certainty": "unknown"}, [F("certainty", "Certainty", "string", "unknown", choices=["unknown", "weak", "moderate", "strong"], widget="dropdown")],
     S("#e67700", "solid", "→", 2), ""),
    (R.BEFORE_AFTER.value, "Before/After", "Time", "{source} comes before {target}", "",
     [T.TEMPORAL], [E.TIMELINE_EVENT.value], [E.TIMELINE_EVENT.value], {"date_certainty": "unknown", "order": "before"},
     [F("order", "Order", "string", "before", choices=["before", "after"], widget="dropdown"),
      F("date_certainty", "Date Certainty", "string", "unknown", choices=["unknown", "approximate", "exact"], widget="dropdown")],
     S("#5c940d", "dash", "timer", 2), ""),
    # v1 types kept so unmigrated data renders; hidden from pickers.
    (R.REASONS.value, "Reasons For", "Argument", "{source} gives reasons for {target}", "Old type; now Supports with role warrant.",
     [T.HIERARCHICAL, T.EVIDENTIARY], [E.REASONING.value], G.ARGUMENT_TARGETS, {"confidence": 0.75, "reasoning_note": ""},
     [F("confidence", "Confidence", "float", 0.75, **UNIT), NOTE], S("#1971c2", "solid", "∴", 2), R.SUPPORTS.value),
    ("relation.attributed_to", "Attributed To", "Citation", "{source} is attributed to {target}", "Old type; now References (attribution).",
     [T.CITATIONAL], [E.QUOTE.value, E.EVIDENCE.value, E.TEXT.value, E.SOURCE.value], [E.SOURCE.value], {"context": ""},
     [F("context", "Context", "string", "")], S(), R.REFERENCES.value),
]
DESCRIPTION = F("description", "Description", "string", "", help="Why these two are connected (shown on hover).")


def register_core_relations(registry):
    for plugin_cls in [EvidenceNodePlugin, ClaimNodePlugin]:
        registry.register_node_plugin(plugin_cls)
    for plugin_cls in [SupportsEdgePlugin, RefutesEdgePlugin, ContradictsEdgePlugin, ImpliesEdgePlugin]:
        registry.register_edge_plugin(plugin_cls)

    for (key, name, group, sentence, help_text, traits, sources, targets, props, fields, style, alias) in RELATIONS:
        if name is None:  # a plugin edge: add picker metadata only
            blueprint = registry.relations[key]
            blueprint.group, blueprint.sentence = group, sentence
            continue
        default_props = dict(props)
        for prop, value in (("label", name), ("color", style.color), ("line_style", style.line_style),
                            ("icon", style.icon), ("weight", style.weight)):
            default_props.setdefault(prop, value)
        registry.register_relation(RelationBlueprint(
            type_key=key, display_name=name, description=help_text, traits=list(traits),
            valid_source_types=list(sources), valid_target_types=list(targets),
            default_properties=default_props, fields=list(fields), visual_style=style,
            group=group, sentence=sentence, help=help_text, deprecated=bool(alias), alias_of=alias,
        ))
    for blueprint in registry.relations.values():
        if not any(field.key == "description" for field in blueprint.fields):
            blueprint.fields = list(blueprint.fields) + [DESCRIPTION]

    for view in [
        ViewBlueprint(ViewType.GRAPH.value, "Graph View"),
        ViewBlueprint(ViewType.EVIDENCE_MAP.value, "Evidence Map", relation_traits=[T.EVIDENTIARY]),
        ViewBlueprint(ViewType.QUESTION_TREE.value, "Question Tree", relation_traits=[T.HIERARCHICAL]),
        ViewBlueprint(ViewType.DEBATE.value, "Debate View", relation_traits=[T.EVIDENTIARY, T.SEMANTIC]),
        ViewBlueprint(ViewType.SOURCE.value, "Source View", relation_traits=[T.HIERARCHICAL, T.CITATIONAL]),
        ViewBlueprint(ViewType.ARGUMENT_OUTLINE.value, "Argument Outline", relation_traits=[T.HIERARCHICAL, T.EVIDENTIARY]),
        ViewBlueprint(ViewType.CONCEPT_MAP.value, "Concept Map", relation_traits=[T.SEMANTIC]),
        ViewBlueprint(ViewType.DATA.value, "Data View"),
        ViewBlueprint(ViewType.CITATION_NETWORK.value, "Citation Network", relation_traits=[T.CITATIONAL]),
        ViewBlueprint(ViewType.TIMELINE.value, "Timeline View", relation_traits=[T.TEMPORAL]),
    ]:
        registry.register_view(view)
