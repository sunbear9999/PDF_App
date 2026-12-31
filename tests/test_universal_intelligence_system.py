import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.models.extraction_models import (
    BibliographyEntry,
    CitationIndex,
    CitationMatch,
    DocumentBlock,
    InTextCitation,
    SourceLocation,
)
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
