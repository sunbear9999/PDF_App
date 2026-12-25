"""Phase 5 coverage, policy, cursor integrity and scoped entity regressions."""
from dataclasses import replace
import sqlite3
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.db.intelligence_artifact_queries import ArtifactSnapshotChanged
from core.models.intelligence_models import ArtifactQuery, ArtifactRecord, RetrievalResult, SourceScope
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.hybrid_retrieval_service import HybridRetrievalService
from core.services.intelligence.legacy_retrieval_adapter import LegacyRetrievalAdapter
from core.services.intelligence.analysis_evidence_preparation_service import AnalysisEvidencePreparationService
from core.services.data.structured_query_service import StructuredQueryService
from core.services.intelligence.artifact_embedding_service import ArtifactEmbeddingService
from core.engine.steps.rag_search_step import RagSearchStep
from core.engine.steps.intelligence_steps import ArtifactRetrieveStep
from core.plugins.plugin_step_protocol import StepContext


@pytest.fixture
def project():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"))
    pm.list_sources = lambda **_: [{"id": "a", "path": "/a.pdf"}, {"id": "b", "path": "/b.pdf"}]
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    yield pm
    pm._conn.close()


def row(identity, *, source="a", kind="sentence", text="Evidence text", **kwargs):
    return ArtifactRecord(artifact_id=identity, source_id=source, artifact_type=kind, exact_text=text, **kwargs)


def test_stream_and_compatibility_lists_cover_more_than_one_page(project):
    db = project.db_intelligence
    db.upsert_artifacts([row(f"s:{index:04}") for index in range(1105)])
    artifacts = ArtifactService(project_manager=project)
    query = ArtifactQuery(source_scope=SourceScope(source_ids=["a"]), limit=73)
    ids = [item["artifact_id"] for item in artifacts.iter_artifacts(query)]
    assert len(ids) == len(set(ids)) == 1105
    assert len(artifacts.get_artifacts("a", {"artifact_types": ["sentence"], "limit": 1105})) == 1105


def test_cursor_is_query_bound_and_invalidated_after_edit(project):
    db = project.db_intelligence
    db.upsert_artifacts([row(f"s:{index}") for index in range(5)])
    query = ArtifactQuery(limit=2)
    cursor = db.query_artifacts(query)["next_cursor"]
    assert db.query_artifacts(replace(query, text="different", cursor=cursor))["invalidated"]
    db.save_artifact_revision("s:1", metadata={"class_label": "evidence"})
    assert db.query_artifacts(replace(query, cursor=cursor))["invalidated"]
    with pytest.raises(ArtifactSnapshotChanged):
        list(db.iter_artifacts(replace(query, cursor=cursor)))
    assert db.query_artifacts(replace(query, cursor="malformed"))["invalidated"]


def test_unknown_scope_fails_closed_and_text_is_literal(project):
    db = project.db_intelligence
    db.upsert_artifacts([row("percent", text="A 50% result"), row("other", text="A 500 result")])
    assert db.query_artifacts(ArtifactQuery(source_scope=SourceScope(unresolved_refs=["missing"])))["items"] == []
    assert db.query_artifacts(ArtifactQuery(source_scope=SourceScope(source_paths=["/unknown.pdf"])))["items"] == []
    assert [item["artifact_id"] for item in db.query_artifacts(ArtifactQuery(text="50%"))["items"]] == ["percent"]


def test_role_section_family_filters_find_deep_matches_and_gate_plugins(project):
    db = project.db_intelligence
    rows = [row(f"s:{index:04}", metadata={"class_label": "claim"}) for index in range(1105)]
    rows.extend([
        row("target", text="Unique benchmark finding", section_path=["Results"], metadata={"class_label": "evidence", "tags": ["reviewed"], "has_citation": True}),
        row("unit", kind="argument_unit", text="Unique benchmark finding", parent_artifact_id="target", section_path=["Results"], metadata={"argument_role": "evidence", "tags": ["reviewed"], "has_citation": True}),
        row("wrong-source", source="b", text="Unique benchmark finding", section_path=["Results"], metadata={"class_label": "evidence", "tags": ["reviewed"], "has_citation": True}),
    ])
    db.upsert_artifacts(rows)
    service = HybridRetrievalService(project_manager=project, artifact_service=ArtifactService(project_manager=project))
    service.register_provider("untrusted", lambda _: [RetrievalResult(artifact_id="wrong-source", artifact_type="sentence", score=1000)])
    plan = service.build_plan("Unique benchmark", allowed_source_ids=["a"], artifact_types=["argument_unit"],
        argument_roles=["evidence"], section_paths=[["Results"]], artifact_families=["argument"],
        tag_filters=["reviewed"], has_citation=True, use_embeddings=False, use_reranker=False, graph_expansion=0)
    assert [item.artifact_id for item in service.retrieve(plan)] == ["unit"]
    assert db.search_artifacts("Unique", limit=1, artifact_query=ArtifactQuery(
        source_scope=SourceScope(source_ids=["a"]), argument_roles=["evidence"],
        artifact_types=["argument_unit"], current_only=True))[0]["artifact_id"] == "unit"
    db.save_artifact_revision("target", review_state="rejected")
    assert service.retrieve(plan) == []


def test_entities_are_selected_by_current_local_mentions_not_cached_source_lists(project):
    db = project.db_intelligence
    db.upsert_artifacts([
        row("entity", source=None, kind="entity", text="Ranked choice voting", metadata={"entity_type": "CONCEPT", "source_ids": ["obsolete"]}),
        row("orphan", source=None, kind="entity", metadata={"entity_type": "CONCEPT", "source_ids": ["a"]}),
        row("a1", kind="entity_mention", text="RCV", parent_artifact_id="entity"),
        row("a2", kind="entity_mention", text="RCV", parent_artifact_id="entity", review_state="rejected"),
        row("b1", source="b", kind="entity_mention", parent_artifact_id="entity"),
    ])
    scoped = db.query_entities(ArtifactQuery(source_scope=SourceScope(source_ids=["a"])))
    entity = scoped["items"][0]
    assert len(scoped["items"]) == 1 and entity["metadata"]["mention_count"] == 1
    assert entity["metadata"]["source_count"] == 1
    assert [item["artifact_id"] for item in entity["mentions"]] == ["a1"]
    whole = db.query_entities(ArtifactQuery())["items"][0]
    assert whole["metadata"]["mention_count"] == whole["metadata"]["source_count"] == 2


def test_lowercase_unaccented_query_anchors_accented_entity_text(project):
    db = project.db_intelligence
    db.upsert_artifacts([
        row("sentence:tiho", text="The Tihō governed the community's obligations."),
        row(
            "entity:tiho", source=None, kind="entity", text="Tihō",
            normalized_key="tiho", metadata={"entity_type": "CONCEPT"},
        ),
        row(
            "mention:tiho", kind="entity_mention", text="Tihō",
            parent_artifact_id="entity:tiho",
            metadata={"evidence_artifact_id": "sentence:tiho"},
        ),
    ])
    service = HybridRetrievalService(project_manager=project)
    plan = service.build_plan(
        "what does the tiho mean", allowed_source_ids=["a"],
        use_embeddings=False, use_reranker=True, graph_expansion=0,
    )

    results = service.retrieve(plan, use_cache=False)

    assert results
    assert results[0].artifact_id == "sentence:tiho"
    assert "Tihō" in results[0].exact_text
    assert results[0].score_breakdown["lexical_rerank"] > 0


def test_chronological_cursor_pages_sort_dates_globally(project):
    db = project.db_intelligence
    db.upsert_artifacts([row(f"date:{year}", kind="date_mention", normalized_text=str(year)) for year in (2020, 1999, 2005, 1980)])
    query = ArtifactQuery(artifact_types=["date_mention"], order_by="date", limit=2)
    assert [item["normalized_text"] for item in db.iter_artifacts(query)] == ["1980", "1999", "2005", "2020"]


def test_analysis_selection_excludes_rejected_evidence_and_reads_all_pages(project):
    db = project.db_intelligence
    db.upsert_artifacts([row(f"s:{i:04}", text=f"The results show usable evidence for section {i}.",
                            section_path=[f"Section {i % 8}"], metadata={"class_label": "evidence"}) for i in range(1105)])
    db.upsert_artifact(row("rejected", text="The secret forbidden evidence should never be selected.", review_state="rejected"))
    service = AnalysisEvidencePreparationService(project_manager=project, artifact_service=ArtifactService(project_manager=project))
    package = service.prepare(mode_id="argument_map", focus="", source_ids=["a"])
    assert "forbidden" not in str(package)
    assert package  # Contract details are exercised by the existing packet tests.


def test_legacy_adapter_filters_plugin_metadata_and_never_invents_artifact_ids():
    raw = {"ids": [["vector:1", "vector:2"]], "documents": [["valid", "leaked"]],
           "metadatas": [[{"source_id": "a", "tag_research": True, "has_citation": True}, {"source_id": "b"}]], "distances": [[0.1, 0.01]]}
    manager = SimpleNamespace(ai_enabled=True, get_embedding=lambda _: [0.1], query_by_raw_embedding=lambda *_, **__: raw)
    adapter = LegacyRetrievalAdapter(manager)
    plan = adapter.build_plan("question", allowed_source_ids=["a"], tag_filters=["research"], has_citation=True)
    result = adapter.retrieve(plan)
    assert len(result) == 1 and result[0].exact_text == "valid"
    assert result[0].artifact_id == "" and result[0].metadata["legacy_unhydrated"]


def test_aggregates_fail_closed_and_return_reproducible_derivations():
    grid = SimpleNamespace(headers=["group", "amount"], rows=[["A", 2], ["A", 3], ["B", 7]])
    service = StructuredQueryService(SimpleNamespace(load_dataset=lambda _: grid))
    assert "error" in service.aggregate("data", "sum", group_by="group")
    assert "error" in service.aggregate("data", "count", filters=[{"column": "missing"}])
    assert "error" in service.aggregate("data", "count", filters=[{"column": "group", "op": "invalid"}])
    result = service.aggregate("data", "sum", "amount", filters=[{"column": "group", "value": "A"}])
    assert result["result"] == 5 and result["derivation"]["input_rows"] == 3
    assert result["derivation"] == service.aggregate("data", "sum", "amount", filters=[{"column": "group", "value": "A"}])["derivation"]
    grid.rows[0][1] = 10
    assert result["derivation"]["input_hash"] != service.aggregate("data", "sum", "amount")["derivation"]["input_hash"]


def test_embeddings_stream_batches_reuse_unchanged_rows_and_refresh_filter_metadata(project):
    db = project.db_intelligence
    db.upsert_artifacts([row(f"s:{index:04}", metadata={"tags": ["research"]}) for index in range(1105)])
    stored, requests = {}, []
    def upsert(**kwargs):
        for identity, metadata in zip(kwargs["ids"], kwargs["metadatas"]):
            stored[identity] = metadata
    def embed(texts):
        requests.append(len(texts))
        return [[0.1, 0.2] for _ in texts]
    collection = SimpleNamespace(upsert=upsert, get=lambda ids, **_: {"ids": [identity for identity in ids if identity in stored]},
                                 delete=lambda ids: [stored.pop(identity, None) for identity in ids])
    manager = SimpleNamespace(ai_enabled=True, embedding_model="model-a", collection=collection, get_batch_embeddings=embed)
    service = ArtifactEmbeddingService(project, manager)
    assert service.embed_source("a") == 1105
    assert max(requests) <= 64 and len(stored) == 1105
    assert stored["s:0000"]["embedding_dimension"] == 2 and stored["s:0000"]["tag_research"]
    signature = db.knowledge_signature()
    requests.clear()
    assert service.embed_source("a") == 1105 and requests == []
    assert signature == db.knowledge_signature()
    db.save_artifact_revision("s:0000", metadata={"tags": ["updated"]})
    assert service.embed_source("a") == 1105 and requests == [1]
    assert stored["s:0000"].get("tag_updated") and not stored["s:0000"].get("tag_research")
    requests.clear()
    manager.embedding_model = "model-b"
    assert service.embed_source("a") == 1105 and sum(requests) == 1105
    assert all(meta["model_name"] == "model-b" for meta in stored.values())


@pytest.mark.parametrize("vectors", [[[float("nan"), 0.1]], [[0.1], [0.1, 0.2]]])
def test_invalid_embedding_dimensions_and_values_fail_explicitly(project, vectors):
    project.db_intelligence.upsert_artifacts([row(f"s:{index}") for index in range(len(vectors))])
    manager = SimpleNamespace(ai_enabled=True, embedding_model="bad-model", collection=SimpleNamespace(),
                              get_batch_embeddings=lambda _: vectors)
    with pytest.raises(ValueError, match="non-finite|dimensions"):
        ArtifactEmbeddingService(project, manager).embed_source("a")


def test_model_dimension_change_reports_index_rebuild_requirement(project):
    project.db_intelligence.upsert_artifact(row("s"))
    def reject(**_):
        raise ValueError("expected dimension 768, got 384")
    manager = SimpleNamespace(ai_enabled=True, embedding_model="new-model", collection=SimpleNamespace(upsert=reject),
                              get_batch_embeddings=lambda _: [[0.1, 0.2]])
    with pytest.raises(RuntimeError, match="new-model.*2 dimensions.*Rebuild"):
        ArtifactEmbeddingService(project, manager).embed_source("a")


def test_explicit_minimum_section_coverage_precedes_repeated_high_ranked_sections():
    from core.models.intelligence_models import RetrievalPlan
    results = [RetrievalResult(artifact_id=f"a{i}", artifact_type="sentence", section_path=["A"], score=10-i) for i in range(3)]
    results.extend([RetrievalResult(artifact_id="b", artifact_type="sentence", section_path=["B"], score=0.2),
                    RetrievalResult(artifact_id="c", artifact_type="sentence", section_path=["C"], score=0.1)])
    plan = RetrievalPlan(query="", max_results=3, min_sections=3, per_section_limit=3)
    covered = HybridRetrievalService._apply_coverage(plan, results)[:3]
    assert {tuple(item.section_path) for item in covered} == {("A",), ("B",), ("C",)}


def test_rag_analysis_workflow_and_plugin_signal_share_filters_and_canonical_locators(project):
    import json
    db = project.db_intelligence
    db.upsert_artifacts([
        row("good", text="Research quote", locator={"page": 3, "char_start": 5, "char_end": 19},
            metadata={"tags": ["research"], "has_citation": True, "block_type": "paragraph"}),
        row("bad", text="Research quote without requested tags"),
        row("out-of-scope", source="b", text="Research quote", metadata={"tags": ["research"], "has_citation": True, "block_type": "paragraph"}),
    ])
    service = HybridRetrievalService(project, artifact_service=ArtifactService(project_manager=project))
    service.register_provider("plugin", lambda _: [
        RetrievalResult(artifact_id=identity, artifact_type="sentence", exact_text="fabricated provider text", locator={"page": 999}, score=20)
        for identity in ("good", "bad", "out-of-scope")])
    plan = service.build_plan("Research", allowed_source_ids=["a"], tag_filters=["research"], has_citation=True,
                              block_types=["paragraph"], use_embeddings=False, use_reranker=False, graph_expansion=0)
    result = service.retrieve(plan)
    assert len(result) == 1 and result[0].artifact_id == "good"
    assert result[0].locator == {"page": 3, "char_start": 5, "char_end": 19}
    assert result[0].exact_text == "Research quote"
    context = StepContext(hybrid_retrieval_service=service)
    workflow = ArtifactRetrieveStep().execute(context, {"plan": plan})
    assert [item["artifact_id"] for item in json.loads(workflow.raw_value)] == ["good"]
    rag = RagSearchStep().execute(context, {"queries": ["Research"], "allowed_source_ids": ["a"],
        "tag_filters": ["research"], "filter_has_citation": True, "filter_block_types": ["paragraph"], "_ui_format": "results_dialog"})
    assert [item["artifact_id"] for item in json.loads(rag.raw_value)] == ["good"]


def test_graph_expansion_retains_only_database_grounded_relation_explanations(project):
    from core.models.intelligence_models import ArtifactEdgeRecord
    db = project.db_intelligence
    db.upsert_artifacts([row("origin", text="Distinctive anchorterm"), row("neighbor", text="Related canonical context")])
    db.upsert_edge(ArtifactEdgeRecord(edge_id="edge", source_artifact_id="origin", target_artifact_id="neighbor",
        edge_type="part_of", evidence_artifact_ids=["origin"], confidence=0.9))
    service = HybridRetrievalService(project, artifact_service=ArtifactService(project_manager=project))
    plan = service.build_plan("anchorterm", allowed_source_ids=["a"], artifact_types=["sentence"],
                              use_embeddings=False, use_reranker=False, graph_expansion=1)
    result = {item.artifact_id: item for item in service.retrieve(plan)}
    path = result["neighbor"].metadata["relation_path"]
    assert path["edge_id"] == "edge" and path["from_artifact_id"] == "origin"
    assert path["evidence_artifact_ids"] == ["origin"]


def test_sql_and_python_eligibility_agree_for_argument_parent_and_review_states(project):
    from core.models.intelligence_models import RetrievalPlan
    from core.db.intelligence_artifact_queries import plan_query
    from core.services.intelligence.artifact_eligibility import is_current_artifact
    db = project.db_intelligence
    cases = [
        ("claim", "claim", "complete", "unreviewed", True),
        ("claim", "evidence", "complete", "unreviewed", True),
        ("claim", "evidence", "complete", "verified", True),
        ("", "evidence", "complete", "unreviewed", True),
        ("claim", "", "complete", "unreviewed", True),
        ("claim", "claim", "stale", "unreviewed", True),
        ("claim", "claim", "failed", "unreviewed", True),
        ("claim", "claim", "complete", "rejected", True),
        ("claim", "claim", "complete", "unreviewed", False),
    ]
    for index, (label, role, status, review, eligible) in enumerate(cases):
        db.upsert_artifacts([
            row(f"parent:{index}", metadata={"class_label": label, "argument_eligible": eligible}),
            row(f"unit:{index}", kind="argument_unit", parent_artifact_id=f"parent:{index}", status=status,
                review_state=review, metadata={"argument_role": role}),
        ])
    for stale in (False, True):
        query = plan_query(RetrievalPlan(query="", artifact_types=["argument_unit"], include_stale=stale), [])
        sql_ids = {item["artifact_id"] for item in db.iter_artifacts(query)}
        python_ids = {item["artifact_id"] for item in db.list_artifacts(artifact_type="argument_unit") if is_current_artifact(db, item, include_stale=stale)}
        assert sql_ids == python_ids


def test_derived_family_includes_plugin_artifact_types(project):
    db = project.db_intelligence
    db.upsert_artifacts([row("custom", kind="plugin:custom"), row("standard")])
    assert [item["artifact_id"] for item in db.iter_artifacts(ArtifactQuery(artifact_families=["derived"]))] == ["custom"]


def test_vector_ledger_changes_invalidate_retrieval_without_invalidating_artifact_pages(project):
    from core.models.intelligence_models import RetrievalPlan
    db = project.db_intelligence
    db.upsert_artifacts([row("one"), row("two")])
    query = ArtifactQuery(limit=1)
    cursor = db.query_artifacts(query)["next_cursor"]
    service = HybridRetrievalService(project)
    plan = RetrievalPlan(query="question", artifact_families=["structure"])
    first_key = service._cache_key(plan)
    values = {"source_id": "a", "status": "complete", "model_name": "embed", "input_hash": "hash"}
    db.upsert_artifact_embedding("one", values)
    completed_key = service._cache_key(plan)
    assert completed_key != first_key
    db.upsert_artifact_embedding("one", values)
    assert service._cache_key(plan) == completed_key
    db.mark_artifact_embeddings_status("a", "failed")
    failed_key = service._cache_key(plan)
    assert failed_key != completed_key
    db.delete_artifact_embeddings(["one"])
    assert service._cache_key(plan) != failed_key
    assert not db.query_artifacts(replace(query, cursor=cursor)).get("invalidated")
