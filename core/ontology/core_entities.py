"""Core actions and entity types registered into the OntologyRegistry."""
from __future__ import annotations

from core.models.ontology_model import EntityType
from core.ontology.blueprints import (
    ActionDefinition, ComputedMetricDefinition, EntityBlueprint, FieldDefinition,
    RenderBlockDefinition, VisualStyleDefinition,
)
from core.ontology.metrics import _rollup, _source_cited_count, _source_in_text_count, _source_most_cited
from core.ontology.plugins import EVIDENCE_RENDER_BLOCKS
from core.ontology import rollup_contract as C
from core.ontology.core_entities_v2 import CLAIM_BADGES, SOURCE_FIELDS, register_v2_entities
from core.ontology.rollup_contract import METRIC_AGAINST_LEGACY, METRIC_LABELS


def register_core_entities(registry):
    for action in [
        ActionDefinition("entity.edit", "Edit", "workspace.node.edit", ["node"], "edit", "Edit note"),
        ActionDefinition("entity.color", "Color", "workspace.node.color", ["node"], "dot", "Change color"),
        ActionDefinition("entity.resize", "Size", "workspace.node.resize", ["node"], "resize", "Change text size"),
        ActionDefinition("entity.change_type", "Type", "workspace.node.change_type", ["node"], "T", "Change node type"),
        ActionDefinition("entity.connect", "Connect", "workspace.node.connect", ["node"], "link", "Connect to another node"),
        ActionDefinition("entity.toggle_children", "Children", "workspace.node.toggle_children", ["node"], "expanded", "Collapse or expand child nodes"),
        ActionDefinition("entity.generate_counterargument", "Generate Counter-Argument", "ontology.blueprint.generate_counterargument", ["node"], "!", "Ask the AI workflow engine for a counter-argument"),
        ActionDefinition("entity.jump_source", "Source", "workspace.node.jump_source", ["node"], "external", "Jump to source"),
        ActionDefinition("entity.copy_citation", "Cite", "workspace.node.copy_citation", ["node"], "C", "Copy citation"),
        ActionDefinition("entity.verify", "Verify", "workspace.node.verify", ["node"], "!", "Verify entity"),
        ActionDefinition("entity.make_claim", "Make Claim", "workspace.node.make_claim", ["node"], "balance",
                         "Create a claim from this quote, linked to it by Supports"),
    ]:
        registry.register_action(action)

    common_blocks = [
        RenderBlockDefinition("header", "header", "properties.title", "Title"),
        RenderBlockDefinition("body", "text", "properties.text", "Text"),
        RenderBlockDefinition("verify", "verify_badge", "state.is_verified", "Verify"),
    ]
    common_actions = ["entity.edit", "entity.color", "entity.resize", "entity.change_type", "entity.connect"]

    def entity(type_key, name, description, properties=None, fields=None, actions=None, metrics=None, hints=None, requires_source=False, on_created=None, render_blocks=None, style=None,
               deprecated=False, alias_of="", metric_profile=None, source_counting="none", help=""):
        style = style or VisualStyleDefinition("#333333")
        default_props = dict(properties or {})
        default_props.setdefault("color", style.color)
        registry.register_entity(EntityBlueprint(
            type_key=type_key, display_name=name, description=description,
            default_properties=default_props, fields=fields or [],
            render_blocks=list(render_blocks or common_blocks), action_ids=actions or list(common_actions),
            computed_metrics=metrics or [], extraction_hints=hints or {},
            requires_source=requires_source, on_created_intents=on_created or [],
            visual_style=style, deprecated=deprecated, alias_of=alias_of,
            metric_profile=list(metric_profile or []), source_counting=source_counting, help=help or description,
        ))

    entity(EntityType.TEXT.value, "Text", "A basic text node.", {"text": "", "title": ""}, style=VisualStyleDefinition("#3b4252"))
    entity(EntityType.QUOTE.value, "Quote", "An exact quotation, or evidence in your own words.",
           {"exact_text": "", "page": None, "source_id": "", "evidence_role": "context", "strength": 1.0},
           fields=[*SOURCE_FIELDS,
                   FieldDefinition("evidence_role", "Evidence role", "string", "context", choices=["supports", "refutes", "mixed", "context"],
                                   widget="dropdown", help="What this quote does; the connection you draw decides the count."),
                   FieldDefinition("strength", "Strength", "float", 1.0, minimum=0.0, maximum=1.0, widget="slider",
                                   help="How strong this piece of evidence is on its own.")],
           hints={"extractors": ["date", "person_org"]}, requires_source=True, style=VisualStyleDefinition("#2d6a4f"),
           render_blocks=[RenderBlockDefinition("source", "chip", "source", "Source"), *common_blocks],
           actions=list(common_actions) + ["entity.make_claim"], source_counting="self")
    
    entity(EntityType.EVIDENCE.value, "Evidence", "Old type; now a Quote with an evidence role.", {"strength": 1.0},
        fields=[FieldDefinition("strength", "Strength", "float", 1.0, minimum=0.0, maximum=1.0)], requires_source=True, style=VisualStyleDefinition("#2d6a4f"),
        deprecated=True, alias_of=EntityType.QUOTE.value)
        
    # Claim is defined once, by ClaimNodePlugin (core/ontology/plugins.py), registered after these.
    evidence_metrics = [
        ComputedMetricDefinition(key, label, (lambda e, r, g, k=key: _rollup(e, r, g)[k]))
        for key, label in METRIC_LABELS.items() if key != METRIC_AGAINST_LEGACY
    ]

    reasoning_blocks = [
        RenderBlockDefinition("body", "text", "properties.text", "Reasoning"),
        *[block for block in EVIDENCE_RENDER_BLOCKS if block.block_type == "metric_badge" and block.id != "confidence"],
        RenderBlockDefinition("role", "field_badge", "properties.reasoning_role", "Role"),
        RenderBlockDefinition("confidence", "field_badge", "properties.confidence", "Conf"),
        RenderBlockDefinition("verify", "verify_badge", "state.is_verified", "Verify"),
    ]
    entity(
        EntityType.REASONING.value,
        "Reasoning",
        "An inferential bridge between evidence and a claim.",
        {"text": "", "reasoning_role": "premise", "confidence": 0.75},
        fields=[
            FieldDefinition("reasoning_role", "Reasoning Role", "string", "premise", choices=["premise", "warrant", "assumption", "interpretation", "limitation"]),
            FieldDefinition("confidence", "Confidence", "float", 0.75, minimum=0.0, maximum=1.0),
        ],
        metrics=list(evidence_metrics),
        actions=list(common_actions) + ["entity.toggle_children"],
        render_blocks=reasoning_blocks,
        style=VisualStyleDefinition("#364fc7"),
        deprecated=True, alias_of=EntityType.CLAIM.value, metric_profile=CLAIM_BADGES, source_counting="rollup",
    )
        
    entity(EntityType.QUESTION.value, "Question", "Open research question.", {"status": "open", "target_section": ""},
        fields=[FieldDefinition("status", "Status", "string", "open", choices=["open", "answered"], widget="dropdown"),
                FieldDefinition("target_section", "Target section", "string", "", help="Which part of the paper this question serves.")],
        render_blocks=[RenderBlockDefinition("header", "header", "properties.title", "Title"),
                       RenderBlockDefinition("body", "text", "properties.text", "Text"),
                       RenderBlockDefinition("progress", "progress", "metrics." + C.METRIC_COMPLETENESS, "Answered"),
                       RenderBlockDefinition("followups", "chip", "metrics." + C.METRIC_FOLLOWUPS, "Follow-ups"),
                       RenderBlockDefinition("claims", "metric_badge", "metrics." + C.METRIC_ANSWER_CLAIMS, "Claims"),
                       RenderBlockDefinition("evidence", "metric_badge", "metrics." + C.METRIC_ANSWER_EVIDENCE, "Evidence"),
                       RenderBlockDefinition("sources", "metric_badge", "metrics." + C.METRIC_SOURCES, "Sources"),
                       RenderBlockDefinition("gaps", "metric_badge", "metrics." + C.METRIC_GAPS, "Gaps"),
                       RenderBlockDefinition("verify", "verify_badge", "state.is_verified", "Verify")],
        metric_profile=[C.METRIC_COMPLETENESS, C.METRIC_ANSWER_CLAIMS, C.METRIC_ANSWER_EVIDENCE, C.METRIC_SOURCES])
        
    entity(EntityType.FINDING.value, "Finding", "Synthesized knowledge.", {"confidence": 0.0})
    entity(EntityType.CONCEPT.value, "Concept", "Topical grouping.", {"category": ""})
    entity(EntityType.LANGUAGE.value, "Language", "A language or dialect mentioned in a source.", {},
           hints={"extractors": ["ner"]}, requires_source=True)
    entity(EntityType.COUNTERARGUMENT.value, "Counterargument", "Old type; now a Claim with role counterargument.",
           {"target_claim_id": "", "severity": "medium"}, metrics=list(evidence_metrics),
           actions=list(common_actions) + ["entity.toggle_children"], render_blocks=list(EVIDENCE_RENDER_BLOCKS),
           style=VisualStyleDefinition("#9c3d54"), deprecated=True, alias_of=EntityType.CLAIM.value,
           metric_profile=CLAIM_BADGES, source_counting="rollup")
    
    entity(EntityType.TIMELINE_EVENT.value, "Timeline Event", "An event with a date.", {"date": "", "certainty": "unknown"}, 
        fields=[
            FieldDefinition("date", "Date / Year", "string", ""),
            FieldDefinition("normalized_date", "Normalized Date", "string", ""),
            FieldDefinition("certainty", "Certainty", "string", "unknown", choices=["exact", "approximate"])
        ], hints={"extractors": ["date"]}, requires_source=True)
        
    entity(EntityType.PERSON_ORG.value, "Person/Org", "Entity recognition.", {"role": ""}, 
        fields=[
            FieldDefinition("role", "Role / Type", "string", "", choices=["", "person", "org", "author"]),
            FieldDefinition("context", "Context", "string", ""),
        ], hints={"extractors": ["ner"]}, requires_source=True)

    # Source nodes show quality metrics when they represent project documents
    # (properties.source_score / highlights_count / citations_count only exist
    # for nodes added via "Add to Workspace" — bibliography citations won't have
    # them, so the badges are silently skipped for those nodes).
    source_blocks = [
        RenderBlockDefinition("header", "header", "properties.title", "Title"),
        RenderBlockDefinition("body", "text", "properties.text", "Text"),
        RenderBlockDefinition("score", "metric_badge", "properties.source_score", "Checks"),
        RenderBlockDefinition("highlights", "metric_badge", "properties.highlights_count", "Highlights"),
        RenderBlockDefinition("citations", "metric_badge", "properties.citations_count", "Refs"),
        RenderBlockDefinition("verify", "verify_badge", "state.is_verified", "Verify"),
    ]
    source_blocks.insert(-1, RenderBlockDefinition("used_by", "metric_badge", "metrics." + C.METRIC_USED_BY, "Used by"))
    entity(EntityType.SOURCE.value, "Source", "A referenced document.", {"title": "", "authors": "", "year": ""},
        fields=[
            FieldDefinition("media_type", "Media", "string", "pdf", choices=["pdf", "png", "table", "url"], widget="dropdown"),
            FieldDefinition("dataset_cutoff", "Data cut-off", "string", "", help="When the data in this source ends (YYYY or YYYY-MM)."),
            FieldDefinition("canonical_source_id", "Project source", "string", "", system=True),
            FieldDefinition("title", "Title", "string", ""),
            FieldDefinition("authors", "Authors", "string", ""),
            FieldDefinition("year", "Year", "string", ""),
            FieldDefinition("doi", "DOI", "string", ""),
            FieldDefinition("bibliography_entry", "Bibliography Entry", "string", ""),
        ], metrics=[
            ComputedMetricDefinition("cited_sources_count", "Bibliography Size", _source_cited_count),
            ComputedMetricDefinition("in_text_citation_count", "In-Text Citations", _source_in_text_count),
            ComputedMetricDefinition("most_cited_source", "Heavily Relied On", _source_most_cited),
        ], hints={"extractors": ["citation", "duplicate_source"]},
        on_created=["document.intent.extract_citations", "document.intent.extract_timeline"],
        render_blocks=source_blocks,
        requires_source=True, metric_profile=[C.METRIC_USED_BY])
        
    entity(EntityType.METHOD.value, "Method", "Research methodology.", {"method_type": ""}, requires_source=True)
    data_blocks = [
        RenderBlockDefinition("header", "header", "properties.title", "Title"),
        RenderBlockDefinition("body", "text", "properties.preview_text", "Preview"),
        RenderBlockDefinition("verify", "verify_badge", "state.is_verified", "Verify"),
    ]
    entity(
        EntityType.DATA_TABLE.value,
        "Data/Table",
        "Structured data.",
        {"units": "", "title": "Dataset", "preview_text": "", "data_dock": {}},
        render_blocks=data_blocks,
        requires_source=False,
        style=VisualStyleDefinition("#155e75"),
    )
    entity(
        EntityType.CHART.value,
        "Chart",
        "A chart or figure: from the Data dock or an image file.",
        {"title": "Chart", "preview_text": "", "data_dock": {}, "media_type": "table", "caption": "", "image_ref": ""},
        fields=[FieldDefinition("caption", "Caption", "string", ""),
                FieldDefinition("media_type", "Media", "string", "table", choices=["table", "png", "pdf", "url"], widget="dropdown"),
                FieldDefinition("dataset_cutoff", "Data cut-off", "string", ""),
                FieldDefinition("image_ref", "Image", "string", "", system=True),
                FieldDefinition("canonical_source_id", "Project source", "string", "", system=True)],
        render_blocks=[RenderBlockDefinition("header", "header", "properties.title", "Title"),
                       RenderBlockDefinition("image", "image", "properties.image_ref", "Image"),
                       RenderBlockDefinition("body", "text", "properties.preview_text", "Preview"),
                       RenderBlockDefinition("source", "chip", "source", "Source"),
                       RenderBlockDefinition("verify", "verify_badge", "state.is_verified", "Verify")],
        requires_source=False,
        style=VisualStyleDefinition("#6d28d9"), source_counting="self",
    )
    register_v2_entities(entity, common_actions)
