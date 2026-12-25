import json
import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QCoreApplication, QEvent

from core.db.intelligence_db import IntelligenceDB
from core.engine.action_model import ActionStep, AIActionBlueprint
from core.engine.default_blueprints import DefaultBlueprints
from core.engine.steps.intelligence_steps import (
    AnalysisOutputWriteStep,
    DeterministicGraphAnalysisStep,
    GraphEnrichmentValidateStep,
)
from core.engine.steps.analysis_send_to_workspace_step import (
    AnalysisSendToWorkspaceStep,
)
from core.models.intelligence_models import ArtifactRecord, ModelCallBudget
from core.models.extraction_models import (
    BibliographyEntry,
    CitationIndex,
    CitationMatch,
    DocumentBlock,
    InTextCitation,
    SourceLocation,
)
from core.plugins.plugin_step_protocol import StepContext
from core.prompt_manager import PromptManager
from core.registries.analysis_mode_registry import (
    AnalysisModeRegistry,
    AnalysisModeSpec,
    builtin_analysis_modes,
)
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.services.intelligence.analysis_mode_service import AnalysisModeService
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import (
    DeterministicGraphAnalysisService,
)
from core.services.intelligence.hybrid_retrieval_service import HybridRetrievalService
from core.services.intelligence.model_dependency_service import ModelDependencyService
from core.services.intelligence.source_intelligence_service import (
    SourceIntelligenceService,
)
from core.services.intelligence.entity_extractor import SPACY_LABEL_MAP
from core.services.extraction.citation_extraction_service import (
    InTextCitationExtractor,
)
from core.services.extraction.citation_matcher import CitationMatcher
from gui.workspace.workspace_view import (
    WorkspaceView,
    analysis_graph_layout,
    analysis_workspace_node_type,
    canonical_analysis_entity_type,
    canonical_analysis_relation_type,
)


APP = QApplication.instance() or QApplication([])


class PM:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self._sources = [{
            "id": "s1", "path": "/project/paper.pdf",
            "source_type": "pdf", "title": "Paper",
        }]

    def list_sources(self, source_type=None, include_removed=False):
        return list(self._sources)

    def get_source_record_by_path(self, path):
        return next((row for row in self._sources if row["path"] == path), None)


def _sentence(index):
    return ArtifactRecord(
        artifact_id=f"sentence:{index}",
        source_id="s1",
        artifact_type="sentence",
        storage_ref_type="sentences",
        storage_ref_id=str(index),
        exact_text=f"Evidence-backed sentence number {index}.",
        metadata={"stage": "claims", "class_label": "claim" if index % 2 else "evidence"},
    )


def test_purge_source_intelligence_removes_ledgers_and_embeddings_only_for_source():
    pm = PM()
    db = pm.db_intelligence
    source_rows = [_sentence(index) for index in range(300)]
    first = source_rows[0]
    second = ArtifactRecord(
        artifact_id="other:sentence", source_id="s2", artifact_type="sentence",
        storage_ref_type="sentences", storage_ref_id="2", exact_text="Keep me.",
    )
    db.upsert_artifacts(source_rows)
    db.upsert_artifact(second)
    db.upsert_artifact_embedding(first.artifact_id, {
        "source_id": "s1", "embedding_ref_id": first.artifact_id,
        "status": "complete",
    })
    db.mark_source_stages_status("s1", "complete", stages=["entities"])
    db.set_backfill_state("s1", selected_stages=["entities"], status="queued")

    assert db.purge_source_intelligence("s1") == len(source_rows)
    assert db.list_artifacts(source_id="s1", limit=10) == []
    assert db.list_artifact_embeddings("s1") == []
    assert db.get_stage_statuses("s1") == {}
    assert db._conn.execute(
        "SELECT COUNT(*) FROM intelligence_artifacts_fts WHERE source_id='s1'"
    ).fetchone()[0] == 0
    assert db.list_artifacts(source_id="s2", limit=10)[0]["artifact_id"] == second.artifact_id


def test_universal_analysis_blueprint_respects_each_mode_budget():
    blueprint = DefaultBlueprints.get_analysis_blueprint(None)
    assert [step.step_type for step in blueprint.steps] == [
        "DETERMINISTIC_GRAPH_ANALYSIS"
    ]
    modes = {mode.id: mode for mode in builtin_analysis_modes()}
    assert {mode.blueprint_id for mode in modes.values()} == {
        "intelligence_analysis_mode"
    }
    assert modes["argument_map"].model_call_budget.max_calls == 2
    assert modes["argument_map"].model_call_budget.allow_repair_calls
    assert modes["timeline"].model_call_budget.max_calls == 0
    assert modes["argument_map_enriched"].model_call_budget.max_calls == 2
    assert modes["argument_map_enriched"].model_call_budget.allow_repair_calls
    registry = build_default_blueprint_registry()
    intelligence_blueprints = [
        definition.id for definition in registry.all()
        if "analysis_mode" in definition.mount_points
    ]
    assert intelligence_blueprints == ["intelligence_analysis_mode"]
    for mode in modes.values():
        blueprint = registry.create(mode.blueprint_id, analysis_spec=mode)
        assert AnalysisModeService._enforce_model_budget(mode, blueprint) == ""
    graph_step = DefaultBlueprints.get_intelligence_mode_graph_blueprint().steps[2]
    assert (
        graph_step.output_schema_prompt_key
        == "Intelligence Mode Graph Output Enforcer v4"
    )
    enforcer = PromptManager.DEFAULT_PROMPTS[
        "Intelligence Mode Graph Output Enforcer v4"
    ]
    assert "thoughts field" in enforcer
    assert "or wrapper" in enforcer
    assert graph_step.llm_options["num_predict"] == 1200
    assert graph_step.output_schema['properties']['x']['maxItems'] == 12
    assert graph_step.output_schema['properties']['u']['maxItems'] == 3
    preparation = DefaultBlueprints.get_intelligence_mode_graph_blueprint().steps[0]
    assert preparation.inputs["stages"] == [
        "parsed_blocks", "sections", "claims",
    ]


def test_reference_results_dialog_receives_bus_and_is_populated():
    fake_view = SimpleNamespace(bus=object(), _theme=lambda: None)
    references = [{"doc_name": "Paper", "occurrences": []}]
    dialog = MagicMock()
    with patch(
        "gui.workspace.workspace_view.EntityRefsDialog", return_value=dialog
    ) as factory:
        WorkspaceView._show_refs_result_dialog(
            fake_view, "Grounded evidence", "node:1", references
        )
    factory.assert_called_once_with(
        "Grounded evidence", "node:1", fake_view.bus, parent=fake_view
    )
    dialog.populate.assert_called_once_with(references)
    dialog.show.assert_called_once()


def test_user_created_graph_mode_uses_universal_master_runner_blueprint():
    mode_registry = AnalysisModeRegistry()
    custom = AnalysisModeSpec(
        id="user_counterargument_map",
        label="Counterargument Map",
        description="Map challenges to a thesis.",
        result_kind="graph",
        execution_class="prepared_blueprint",
        model_call_budget=ModelCallBudget(
            allowed_roles=["main_answer_model"], max_calls=1,
        ),
    )
    mode_registry.register(custom)

    class _Signal:
        def __init__(self):
            self.calls = []

        def emit(self, *args):
            self.calls.append(args)

    bus = SimpleNamespace(
        workflow_action_requested=_Signal(),
        analysis_result_changed=_Signal(),
    )
    service = AnalysisModeService(
        mode_registry=mode_registry,
        blueprint_registry=build_default_blueprint_registry(),
        project_manager=PM(),
        bus=bus,
    )
    result = service.run(
        custom.id,
        {
            "source_id": "s1",
            "allowed_source_ids": ["s1"],
            "analysis_focus": "Challenge the central thesis",
            "selected_model": "local-main",
        },
        target_id="analysis_tab",
    )
    assert result["status"] == "dispatched"
    assert result["blueprint_id"] == "intelligence_analysis_mode"
    payload = bus.workflow_action_requested.calls[0][1]
    assert payload.blueprint_id == "intelligence_analysis_mode"
    assert payload.initial_state["analysis_mode_id"] == custom.id
    inherited = json.loads(payload.initial_state["analysis_graph_contract"])
    assert inherited["density"] == "standard"
    assert inherited["requires_exact_quotes"] is True
    assert inherited["allow_repair_call"] is False
    assert [step.step_type for step in payload.blueprint.steps] == [
        "SOURCE_STAGE", "DETERMINISTIC_GRAPH_ANALYSIS", "LLM_QUERY",
        "GRAPH_ENRICH_VALIDATE", "BRANCH", "ANALYSIS_OUTPUT_WRITE",
    ]


def test_builtin_graph_contract_is_part_of_cache_and_runner_state():
    registry = AnalysisModeRegistry()
    argument_mode = next(
        mode for mode in builtin_analysis_modes() if mode.id == "argument_map"
    )
    registry.register(argument_mode)

    class _Signal:
        def __init__(self):
            self.calls = []

        def emit(self, *args):
            self.calls.append(args)

    bus = SimpleNamespace(
        workflow_action_requested=_Signal(),
        analysis_result_changed=_Signal(),
    )
    service = AnalysisModeService(
        mode_registry=registry,
        blueprint_registry=build_default_blueprint_registry(),
        project_manager=PM(),
        bus=bus,
    )
    params = {
        "doc_path": "/project/paper.pdf",
        "source_id": "s1",
        "allowed_source_ids": ["s1"],
        "analysis_focus": "How is bias measured?",
        "selected_model": "main-a",
    }
    first_hash = service._params_hash({
        **params,
        "analysis_graph_contract": json.dumps(argument_mode.graph_contract),
    })
    second_hash = service._params_hash({
        **params,
        "selected_model": "main-b",
        "analysis_graph_contract": json.dumps(argument_mode.graph_contract),
    })
    assert first_hash != second_hash
    result = service.run("argument_map", params, target_id="analysis_tab")
    assert result["status"] == "dispatched"
    state = bus.workflow_action_requested.calls[0][1].initial_state
    contract = json.loads(state["analysis_graph_contract"])
    assert contract["node_types"][:3] == [
        "methodology", "claim", "reasoning"
    ]


def test_spacy_place_labels_have_one_user_facing_canonical_type():
    assert {
        SPACY_LABEL_MAP[label] for label in ("GPE", "LOC", "FAC")
    } == {"LOCATION"}


def test_grouped_and_legal_citations_map_to_every_bibliography_entry():
    entries = [
        BibliographyEntry(
            entry_id="one", doc_id="s1", raw_text="[1] Smith (2020). A.",
            authors=["Smith"], first_author_surname="Smith", year="2020",
            reference_number="1",
        ),
        BibliographyEntry(
            entry_id="two", doc_id="s1", raw_text="[2] Jones (2021). B.",
            authors=["Jones"], first_author_surname="Jones", year="2021",
            reference_number="2",
        ),
        BibliographyEntry(
            entry_id="case", doc_id="s1",
            raw_text="Roe v. Wade, 410 U.S. 113 (1973).",
        ),
    ]
    block = DocumentBlock(
        block_id="body", doc_id="s1", page_num=1, block_type="paragraph",
        exact_text=(
            "Both studies matter [1, 2]. Prior work "
            "(Smith, 2020; Jones, 2021) agrees. "
            "The court ruled in 410 U.S. 113 (1973)."
        ),
        normalized_text="",
    )
    citations = InTextCitationExtractor().extract([block], "s1")
    numeric = next(
        citation for citation in citations
        if citation.citation_type == "numeric"
    )
    numeric_matches = CitationMatcher().match_all([numeric], entries)
    assert {
        match.bibliography_entry_id for match in numeric_matches
    } == {"one", "two"}
    author_year = [
        citation for citation in citations
        if citation.citation_type == "author_year"
        and ";" not in citation.raw_text
    ]
    assert {
        match.bibliography_entry_id
        for match in CitationMatcher().match_all(author_year, entries)
        if match.confidence > 0
    } >= {"one", "two"}
    legal = next(
        citation for citation in citations if citation.citation_type == "legal"
    )
    legal_match = CitationMatcher().match(legal, entries)
    assert legal_match.bibliography_entry_id == "case"
    assert legal_match.confidence >= 0.85


def test_graph_storage_is_complete_and_disconnected_components_remain(tmp_path):
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    for index in range(250):
        pm.db_intelligence.upsert_artifact(_sentence(index))
    # Create two independent components and attach exact sentence evidence.
    artifacts.link_artifacts(
        "sentence:0", "sentence:1", "supports",
        evidence_artifact_ids=["sentence:0", "sentence:1"],
    )
    artifacts.link_artifacts(
        "sentence:248", "sentence:249", "supports",
        evidence_artifact_ids=["sentence:248", "sentence:249"],
    )
    result = DeterministicGraphAnalysisService(
        project_manager=pm, artifact_service=artifacts
    ).run(source_ids=["s1"])
    graph = result.output
    assert graph["complete_node_count"] == 250
    assert len(graph["visible_node_ids"]) == 200
    assert graph["has_more_nodes"] is True
    assert len(graph["relations"]) == 2
    assert all(edge["evidence_ids"] for edge in graph["relations"])
    # Unreviewed support assertions remain visible as suggestions, but do not
    # merge verified network components or inflate centrality.
    assert len(graph["communities"]) == 250
    assert all(edge["suggested"] for edge in graph["relations"])
    assert not any(node.get("title") == "Document synthesis" for node in graph["entities"])


def test_invalid_graph_enrichment_is_kept_out_of_asserted_graph():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(_sentence(1))
    step = GraphEnrichmentValidateStep()
    result = step.execute(
        StepContext(project_manager=pm, artifact_service=artifacts),
        {
            "source_id": "s1",
            "graph": json.dumps({"entities": [{"id": "sentence:1", "text": "one"}]}),
            "enrichment": json.dumps({
                "proposed_relations": [{
                    "source_id": "sentence:1",
                    "target_id": "invented",
                    "type": "supports",
                    "evidence_ids": ["invented_quote"],
                }]
            }),
        },
    )
    payload = json.loads(result.raw_value)
    assert payload["suggested_relations"] == []
    assert len(payload["rejected_proposals"]) == 1
    assert pm.db_intelligence.list_edges("sentence:1") == []


def test_mode_graph_hydration_returns_the_selected_typed_graph():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    for index in range(3):
        pm.db_intelligence.upsert_artifact(_sentence(index))
    step = GraphEnrichmentValidateStep()
    result = step.execute(
        StepContext(
            project_manager=pm,
            artifact_service=artifacts,
            state={
                "analysis_mode_id": "claim_tracking",
                "analysis_mode_label": "Claim Tracking",
                "analysis_focus": "sentence",
                "analysis_graph_contract": json.dumps({
                    "node_types": [
                        "tracked_claim", "supporting_claim", "evidence"
                    ],
                    "relation_types": ["supports", "supported_by"],
                    "root_roles": ["tracked_claim"],
                    "required_roles": ["tracked_claim", "evidence"],
                    "min_proposition_nodes": 2,
                    "min_evidence_nodes": 1,
                    "min_branches": 1,
                    "min_sections": 1,
                }),
            },
        ),
        {
            "source_id": "s1",
            "graph": {
                "output": {
                    "entities": [
                        {"id": f"sentence:{index}", "type": "claim", "text": str(index)}
                        for index in range(3)
                    ],
                    "relations": [],
                }
            },
            "enrichment": {
                "title": "Tracked Claim",
                "analysis_nodes": [{
                    "id": "root",
                    "type": "tracked_claim",
                    "title": "Pinned claim",
                    "text": "The model must preserve the user's tracked claim.",
                    "evidence_ids": [],
                }, {
                    "id": "support",
                    "type": "supporting_claim",
                    "title": "Observed support",
                    "text": "The source supports the tracked claim.",
                    "evidence_ids": ["sentence:1"],
                }, {
                    "id": "quote",
                    "type": "evidence",
                    "title": "Direct evidence",
                    "text": "A model-authored quote that must be discarded.",
                    "evidence_ids": ["sentence:0"],
                    "primary_evidence_id": "sentence:0",
                }],
                "analysis_relations": [{
                    "source_id": "support",
                    "target_id": "root",
                    "type": "supports",
                    "evidence_ids": ["sentence:1"],
                }, {
                    "source_id": "support",
                    "target_id": "quote",
                    "type": "supported_by",
                    "evidence_ids": ["sentence:0"],
                }],
            },
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["template_title"] == "Tracked Claim"
    # The application adds the exact source sentence cited by the supporting
    # claim as a second evidence leaf.
    assert graph["selected_node_count"] == 4
    assert graph["complete_base_node_count"] == 3
    assert {node["type"] for node in graph["entities"]} == {
        "entity.claim", "entity.evidence"
    }
    assert {edge["type"] for edge in graph["relations"]} == {
        "relation.supports", "relation.derived_from"
    }
    quote = next(
        node for node in graph["entities"] if node["type"] == "entity.evidence"
    )
    assert quote["exact_text"] == "Evidence-backed sentence number 0."
    assert "model-authored quote" not in quote["text"]
    assert graph["diagnostics"]["focused_deterministic_fallback"] is False


def test_compact_partial_mode_graph_is_rejected_instead_of_publishing_prefix():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    for index in range(3):
        pm.db_intelligence.upsert_artifact(_sentence(index))
    step = GraphEnrichmentValidateStep()
    result = step.execute(
        StepContext(
            project_manager=pm,
            artifact_service=artifacts,
            state={
                "analysis_mode_id": "argument_map",
                "analysis_mode_label": "Argument Map",
                "analysis_focus": "how to measure model bias",
                "analysis_graph_contract": json.dumps({
                    "node_types": [
                        "methodology", "claim", "reasoning", "evidence",
                        "limitation",
                    ],
                    "relation_types": ["reasons", "critiques", "supports"],
                    "max_nodes": 12,
                    "max_relations": 20,
                }),
            },
        ),
        {
            "source_id": "s1",
            "graph": {
                "output": {
                    "entities": [
                        {
                            "id": f"sentence:{index}",
                            "type": "claim",
                            "text": f"Evidence-backed sentence number {index}.",
                        }
                        for index in range(3)
                    ],
                    "relations": [],
                }
            },
            # This is a valid prefix of a response whose optional cross_links
            # array was cut off. Parent links keep the useful prefix complete.
            "enrichment": {
                "title": "Bias measurement method",
                "nodes": [{
                    "id": "root",
                    "role": "methodology",
                    "label": "Compare boundary-sensitive scores",
                    "statement": "Measure bias by comparing contextual and knowledge-boundary scores.",
                    "evidence": ["0"],
                    "parent": "",
                    "relation": "",
                }, {
                    "id": "reason",
                    "role": "reasoning",
                    "label": "Comparison exposes divergence",
                    "statement": "Score divergence reveals context-sensitive model behavior.",
                    "evidence": ["sentence:1"],
                    "parent": "root",
                    "relation": "reasons",
                }, {
                    "id": "reason2",
                    "role": "reasoning",
                    "label": "Local comparison exposes bias",
                    "statement": "Comparing local corpora distinguishes contextual bias from knowledge gaps.",
                    "evidence": ["sentence:2"],
                    "parent": "root",
                    "relation": "reasons",
                }, {
                    "id": "limit",
                    "role": "limitation",
                    "label": "Coverage remains local",
                    "statement": "The measurement depends on the represented contexts.",
                    "evidence": ["sentence:2"],
                    "parent": "root",
                    "relation": "critiques",
                }],
            },
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["diagnostics"]["structured_model_output_valid"] is False
    assert graph["diagnostics"]["focused_deterministic_fallback"] is True
    assert graph["diagnostics"]["preserved_grounded_prefix"] is False
    assert graph["diagnostics"]["needs_repair"] is True
    assert graph["entities"] == []


def test_argument_map_rejects_a_single_generic_reasoning_branch():
    nodes = [{
        "id": "root", "analysis_role": "claim",
        "title": "Existing evaluation is limited",
        "text": "Existing bias evaluation is limited.",
    }, {
        "id": "reason", "analysis_role": "reasoning",
        "title": "Context matters", "text": "Context matters.",
    }, {
        "id": "quote", "analysis_role": "evidence",
        "title": "Direct evidence", "text": "Exact source text.",
    }]
    relations = [{
        "source": "reason", "target": "root", "type": "relation.reasons",
    }, {
        "source": "quote", "target": "reason", "type": "relation.supports",
    }, {
        "source": "quote", "target": "root", "type": "relation.supports",
    }]
    assert not GraphEnrichmentValidateStep._mode_graph_is_structured(
        "argument_map", nodes, relations, "tracking bias in llms"
    )


def test_mode_graph_prompt_package_is_section_diverse_and_references_canonical_quotes():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    for index in range(40):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=f"sentence:packed:{index}",
            source_id="s1",
            artifact_type="sentence",
            storage_ref_type="sentences",
            storage_ref_id=str(index),
            exact_text=f"Bias evaluation method evidence sentence {index}.",
            metadata={"class_label": "claim"},
        ))
    for index in range(10):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=f"summary:packed:{index}",
            source_id="s1",
            artifact_type="summary",
            storage_ref_type="section_summary",
            storage_ref_id=str(index),
            exact_text=f"Overview summary about bias evaluation {index}.",
            metadata={"stage": "summaries"},
        ))
    result = DeterministicGraphAnalysisStep().execute(
        StepContext(project_manager=pm, artifact_service=artifacts, state={}),
        {
            "source_id": "s1",
            "mode_id": "argument_map",
            "analysis_focus": "tracking bias in llms",
        },
    )
    package = json.loads(result.state_updates["deterministic_graph_context"])
    assert "entities" not in package
    assert package["mode"] == "argument_map"
    assert 2 <= len(package["sections"]) <= 8
    quote_rows = [
        quote
        for section in package["sections"]
        for quote in section["quotes"]
    ]
    assert len(quote_rows) >= 6
    assert {quote["q"] for quote in quote_rows} == {
        f"q{index}" for index in range(1, len(quote_rows) + 1)
    }
    assert len(result.state_updates["deterministic_graph_context"]) < 11000
    assert result.state_updates["analysis_evidence_selection_ids"] == []
    assert set(result.state_updates["analysis_evidence_aliases"].values()) <= {
        f"sentence:packed:{index}" for index in range(40)
    }
    assert pm.db_intelligence.list_artifacts(
        artifact_type="analysis_quote", limit=10
    ) == []


def test_compact_universal_graph_uses_quote_aliases_and_saves_assigned_roles():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    for index in range(4):
        pm.db_intelligence.upsert_artifact(_sentence(index))
    state = {
        "analysis_mode_id": "argument_map",
        "analysis_mode_label": "Argument Map",
        "analysis_focus": "how to measure bias",
        "analysis_evidence_focus_signature": "focus-1",
        "analysis_evidence_aliases": {
            f"q{index + 1}": f"sentence:{index}" for index in range(4)
        },
        "analysis_graph_contract": json.dumps({
            "node_types": [
                "methodology", "claim", "reasoning", "evidence",
                "limitation",
            ],
            "relation_types": ["reasons", "supports", "critiques"],
            "root_roles": ["methodology"],
            "required_roles": ["methodology", "reasoning", "evidence"],
            "min_proposition_nodes": 4,
            "min_evidence_nodes": 4,
            "min_branches": 3,
            "min_sections": 1,
        }),
    }
    result = GraphEnrichmentValidateStep().execute(
        StepContext(
            project_manager=pm,
            artifact_service=artifacts,
            state=state,
        ),
        {
            "source_id": "s1",
            "graph": {
                "output": {
                    "entities": [
                        {
                            "id": f"sentence:{index}",
                            "type": "claim",
                            "artifact_type": "sentence",
                            "text": f"Evidence-backed sentence number {index}.",
                        }
                        for index in range(4)
                    ],
                    "relations": [],
                }
            },
            "enrichment": {
                "t": "Bias measurement",
                "n": [{
                    "i": "n1", "r": "methodology", "l": "Compare scores",
                    "s": "Measure bias by comparing contextual scores.",
                    "q": ["q1"], "p": "", "e": "",
                }, {
                    "i": "n2", "r": "reasoning", "l": "Context contrast",
                    "s": "Context contrasts reveal divergent model behavior.",
                    "q": ["q2"], "p": "n1", "e": "reasons",
                }, {
                    "i": "n3", "r": "reasoning", "l": "Boundary contrast",
                    "s": "Knowledge boundaries separate bias from missing knowledge.",
                    "q": ["q3"], "p": "n1", "e": "reasons",
                }, {
                    "i": "n4", "r": "limitation", "l": "Coverage limit",
                    "s": "The score depends on represented contexts.",
                    "q": ["q4"], "p": "n1", "e": "critiques",
                }],
                "x": [],
            },
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["template_title"] == "Bias measurement"
    from core.ontology.registry import OntologyRegistry
    ontology = OntologyRegistry()
    types = {node['id']: node['type'] for node in graph['entities']}
    assert all(ontology.validate_relation(edge['type'], types[edge['source']], types[edge['target']])
               for edge in graph['relations'])
    assert graph["diagnostics"]["structured_model_output_valid"] is True
    assert {node["analysis_role"] for node in graph["entities"]} >= {
        "methodology", "reasoning", "limitation", "evidence",
    }
    role_artifacts = [
        pm.db_intelligence.get_artifact(artifact_id)
        for artifact_id in graph["suggestion_artifact_ids"]
    ]
    assert role_artifacts
    assert {
        (row.get("metadata") or {}).get("analysis_role")
        for row in role_artifacts
    } >= {"methodology", "reasoning", "limitation"}
    assert pm.db_intelligence.list_artifacts(
        artifact_type="analysis_quote", limit=10
    ) == []


def test_send_blueprint_embeds_the_exact_clicked_result():
    selected = {
        "run_id": "new-run",
        "entities": [{"id": "new", "type": "entity.claim"}],
        "relations": [],
    }
    blueprint = DefaultBlueprints.get_analysis_send_to_workspace_blueprint(
        result=selected,
        workspace_id=7,
    )
    selected["entities"].append({"id": "mutated"})
    step = blueprint.steps[0]
    assert step.inputs["workspace_id"] == 7
    assert step.inputs["result"]["run_id"] == "new-run"
    assert [node["id"] for node in step.inputs["result"]["entities"]] == ["new"]


def test_workspace_import_type_normalization_preserves_analysis_semantics():
    assert canonical_analysis_entity_type("methodology") == "entity.method"
    assert canonical_analysis_entity_type("", "reasoning") == "entity.reasoning"
    assert canonical_analysis_entity_type("counterclaim") == "entity.counterargument"
    assert canonical_analysis_entity_type("limitation") == "entity.counterargument"
    assert canonical_analysis_relation_type("supported_by") == "relation.supports"
    assert canonical_analysis_relation_type("reasons") == "relation.reasons"
    assert analysis_workspace_node_type("entity.evidence") == "workspace.node.quote"
    assert analysis_workspace_node_type("entity.reasoning") == "workspace.node.text"


def test_workspace_analysis_layout_places_evidence_below_reasoning_and_root():
    entities = [{
        "id": "root", "type": "entity.method", "analysis_role": "methodology",
        "title": "Method",
    }, {
        "id": "reason", "type": "entity.reasoning", "analysis_role": "reasoning",
        "title": "Reason",
    }, {
        "id": "evidence", "type": "entity.evidence", "analysis_role": "evidence",
        "title": "Direct evidence",
    }]
    relations = [{
        "source": "reason", "target": "root", "type": "relation.reasons",
    }, {
        "source": "evidence", "target": "reason", "type": "relation.supports",
    }]
    positions = analysis_graph_layout(entities, relations, 500, 500)
    assert positions["root"][1] < positions["reason"][1]
    assert positions["reason"][1] < positions["evidence"][1]


def test_invalid_mode_output_never_falls_back_to_the_entity_catalog():
    step = GraphEnrichmentValidateStep()
    result = step.execute(
        StepContext(state={"analysis_focus": "measure bias"}),
        {
            "graph": {
                "output": {
                    "entities": [
                        {"id": "org:1", "type": "ORG", "text": "University"},
                        {"id": "place:1", "type": "LOCATION", "text": "New Zealand"},
                        {
                            "id": "sentence:1",
                            "type": "claim",
                            "text": "Bias is measured with comparative scores.",
                        },
                    ],
                    "relations": [],
                }
            },
            "enrichment": {},
        },
    )
    graph = json.loads(result.raw_value)
    assert graph["entities"] == []
    assert graph["relations"] == []
    assert graph["diagnostics"]["fallback_to_complete_graph"] is False
    assert graph["diagnostics"]["focused_deterministic_fallback"] is True


def test_send_analysis_to_workspace_emits_one_incremental_import_event():
    step = AnalysisSendToWorkspaceStep()
    entities = [{"id": f"n{index}", "type": "entity.claim", "text": str(index)}
                for index in range(60)]
    result = step.execute(
        StepContext(state={}),
        {
            "workspace_id": 2,
            "result": {
                "entities": entities,
                "relations": [{
                    "source": "n0", "target": "n1", "type": "relation.supports"
                }],
            },
        },
    )
    assert result.raw_value["queued_incrementally"] is True
    assert result.raw_value["entity_count"] == 60
    import_events = [
        event for event in result.system_events
        if event.payload.get("intent") == "IMPORT_GRAPH"
    ]
    assert len(import_events) == 1
    assert len(import_events[0].payload["data"]["graph"]["entities"]) == 60


def test_source_scoped_graph_includes_project_canonical_entities():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    pm.db_intelligence.upsert_artifact(_sentence(1))
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="entity:denver",
        source_id=None,
        artifact_type="entity",
        storage_ref_type="entity_resolution",
        storage_ref_id="LOCATION|denver",
        exact_text="Denver",
        normalized_key="denver",
        metadata={
            "stage": "entities",
            "entity_type": "LOCATION",
            "source_ids": ["s1"],
        },
    ))
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="mention:denver", source_id="s1", artifact_type="entity_mention",
        parent_artifact_id="entity:denver", exact_text="Denver",
        metadata={"entity_type": "LOCATION"},
    ))
    graph = DeterministicGraphAnalysisService(
        project_manager=pm, artifact_service=artifacts
    ).run(source_ids=["s1"], persist=False).output
    node = next(
        item for item in graph["entities"] if item["id"] == "entity:denver"
    )
    assert node["type"] == "LOCATION"


def test_source_scope_resolves_ids_separately_from_vector_document_names():
    pm = PM()
    retrieval = HybridRetrievalService(project_manager=pm)
    plan = retrieval.build_plan("question", allowed_docs=["paper.pdf"])
    assert plan.source_scope.source_ids == ["s1"]
    assert "/project/paper.pdf" in plan.source_scope.source_paths
    assert "paper.pdf" in plan.source_scope.display_names
    assert retrieval._vector_doc_filters(plan) != ["s1"]


def test_model_paths_do_not_depend_on_working_directory(tmp_path, monkeypatch):
    model_root = tmp_path / "user-data" / "models"
    service = ModelDependencyService(models_root=str(model_root))
    monkeypatch.chdir(tmp_path)
    assert os.path.isabs(service.model_dir("cross_encoder"))
    assert service.model_dir("cross_encoder").startswith(str(model_root))
    dep = next(row for row in service.list_dependencies() if row["id"] == "cross_encoder")
    assert dep["status"] == "missing"
    assert dep["destination"] == service.model_dir("cross_encoder")


def test_analysis_budget_rejects_extra_calls_and_routes_visible_output():
    spec = AnalysisModeSpec(
        id="bounded",
        label="Bounded",
        description="",
        model_call_budget=ModelCallBudget(
            allowed_roles=["main_answer_model"],
            max_calls=1,
            max_input_tokens=1000,
            max_output_tokens=200,
        ),
    )
    blueprint = AIActionBlueprint(
        name="bounded",
        description="",
        steps=[
            ActionStep(
                "one", "LLM_QUERY",
                model_role="main_answer_model",
                llm_options={"num_ctx": 9000, "num_predict": 900},
                ui_format="live_stream",
                ui_target="chat_dock",
            ),
            ActionStep(
                "two", "LLM_QUERY",
                model_role="main_answer_model",
            ),
        ],
    )
    error = AnalysisModeService._enforce_model_budget(spec, blueprint)
    assert "exceeds its model-call budget" in error
    blueprint.steps.pop()
    assert AnalysisModeService._enforce_model_budget(spec, blueprint) == ""
    assert blueprint.steps[0].llm_options["num_predict"] == 200
    assert blueprint.steps[0].llm_options["num_ctx"] == 1200
    AnalysisModeService._route_visible_outputs(blueprint, "analysis_tab")
    assert blueprint.steps[0].ui_target == "analysis_tab"


def test_analysis_output_is_persisted_without_self_invalidating_cache():
    pm = PM()
    artifacts = ArtifactService(project_manager=pm)
    before = pm.db_intelligence.analysis_input_signature()
    result = AnalysisOutputWriteStep().execute(
        StepContext(
            project_manager=pm,
            artifact_service=artifacts,
            state={"selected_model": "local-main"},
        ),
        {
            "mode": "qa",
            "result_kind": "narrative",
            "artifact_type": "analysis_answer",
            "output": "Evidence-backed answer.",
            "evidence": json.dumps([{"artifact_id": "sentence:1"}]),
            "source_id": "s1",
            "params_hash": "params",
            "doc_hash": "doc",
            "model_role": "main_answer_model",
        },
    )
    envelope = json.loads(result.raw_value)
    cached = pm.db_intelligence.get_analysis_run("qa", "params", "doc")
    assert envelope["output_artifact_ids"]
    assert cached["output"]["output"]["content"] == "Evidence-backed answer."
    assert pm.db_intelligence.analysis_input_signature() == before


def test_unvalidated_onnx_folder_is_broken_and_remove_is_scoped(tmp_path):
    service = ModelDependencyService(models_root=str(tmp_path / "models"))
    model_dir = service.model_dir("cross_encoder")
    os.makedirs(model_dir, exist_ok=True)
    for name in ("model.onnx", "tokenizer.json"):
        with open(os.path.join(model_dir, name), "wb") as stream:
            stream.write(b"not-a-validated-model")
    assert service.status("cross_encoder") == "broken"
    result = service.remove("cross_encoder")
    assert result["ok"] is True
    assert not os.path.exists(model_dir)


def test_citation_artifacts_include_evidence_backed_match_edges():
    pm = PM()
    index = CitationIndex(
        doc_id="s1",
        bibliography_entries=[
            BibliographyEntry(
                entry_id="bib-1",
                doc_id="s1",
                raw_text="Smith (2020). Evidence.",
                authors=["Smith"],
                year="2020",
                location=SourceLocation(
                    doc_id="s1", page_num=9, block_id="references"
                ),
            )
        ],
        in_text_citations=[
            InTextCitation(
                citation_id="cite-1",
                doc_id="s1",
                raw_text="(Smith, 2020)",
                context_text="Prior work (Smith, 2020) supports this claim.",
                location=SourceLocation(
                    doc_id="s1", page_num=2, block_id="body"
                ),
            )
        ],
        citation_matches=[
            CitationMatch(
                match_id="match-1",
                in_text_citation_id="cite-1",
                bibliography_entry_id="bib-1",
                confidence=0.92,
                reason="author+year matched",
            )
        ],
    )

    class _Extraction:
        def get_citation_index(self, key):
            return index if key in {"s1", "/project/paper.pdf"} else None

    artifacts = ArtifactService(
        project_manager=pm,
        document_extraction_service=_Extraction(),
    )
    artifacts.sync_extraction_artifacts("s1", stages=["citations"])
    citation = pm.db_intelligence.list_artifacts(
        source_id="s1", artifact_type="in_text_citation", limit=1
    )[0]
    edges = pm.db_intelligence.list_edges(citation["artifact_id"])
    assert len(edges) == 1
    assert edges[0]["edge_type"] == "cites"
    assert edges[0]["assertions"][0]["evidence_artifact_id"] == citation["artifact_id"]
    graph = SourceIntelligenceService(
        project_manager=pm,
        artifact_service=artifacts,
    ).build_citation_map("s1")
    assert graph["diagnostics"] == {
        "source_id": "s1",
        "bibliography_entries": 1,
        "in_text_citations": 1,
    }
    assert [entity["type"] for entity in graph["entities"]].count(
        "entity.quote"
    ) == 1
    assert {
        relation["type"] for relation in graph["relations"]
    } == {"relation.references", "relation.cited_at"}
    bibliography_node = next(
        entity for entity in graph["entities"]
        if entity["type"] == "entity.source"
        and entity.get("artifact_id") != graph["entities"][0]["artifact_id"]
    )
    assert bibliography_node["page_num"] == 9
