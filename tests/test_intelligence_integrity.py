"""Regression cases for trust boundaries in the intelligence pipeline."""
import sqlite3
import hashlib
from unittest.mock import MagicMock, patch

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactEdgeRecord, ArtifactRecord, RetrievalResult
from core.services.intelligence.artifact_embedding_service import ArtifactEmbeddingService
from core.services.intelligence.hybrid_retrieval_service import HybridRetrievalService
from core.models.producer_contract import ProducerContext
from core.services.intelligence.intelligence_scheduler import IntelligenceScheduler
from core.services.intelligence.producers.claims_producer import ClaimsProducer
from core.services.intelligence.sentence_classifier_service import SentenceClassifierService
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from core.services.intelligence.source_intelligence_service import SourceIntelligenceService
from core.services.intelligence.source_intelligence_events import video_status
from core.utils.context_budget import fit_text_request
from core.engine.steps.llm_query_step import LLMQueryStep
from core.services.intelligence.model_role_service import ModelRoleService
from core.services.intelligence.artifact_eligibility import is_current_artifact
from core.llm_manager import OllamaProvider
from core.utils.state_resolver import StateResolver


class Project:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self.settings = {}
        self.sources = [{"id": "s1", "path": "/tmp/one.pdf", "title": "one.pdf",
                         "source_type": "pdf"}]

    def list_sources(self, include_removed=False):
        return self.sources

    def get_metadata(self, key, default=None):
        return self.settings.get(key, default)

    def set_metadata(self, key, value):
        self.settings[key] = value


def artifact(artifact_id="a1", text="Original text", **kwargs):
    return ArtifactRecord(
        artifact_id=artifact_id, source_id="s1", artifact_type="sentence",
        storage_ref_type="sentences", storage_ref_id=artifact_id,
        exact_text=text, **kwargs,
    )


def test_rerun_preserves_human_correction_and_search_text():
    pm = Project()
    db = pm.db_intelligence
    db.upsert_artifact(artifact(metadata={"class_label": "claim"}))
    db.save_artifact_revision("a1", exact_text="Corrected text",
                              metadata={"class_label": "evidence"})
    db.upsert_artifact(artifact(metadata={"class_label": "claim"}))

    row = db.get_artifact("a1")
    assert row["exact_text"] == "Corrected text"
    assert row["metadata"]["class_label"] == "evidence"
    assert row["review_state"] == "corrected"
    assert db.search_artifacts("Corrected", limit=5)[0]["artifact_id"] == "a1"


def test_retrieval_uses_canonical_review_state_for_vector_and_cached_hits():
    pm = Project()
    db = pm.db_intelligence
    db.upsert_artifact(artifact(text="Confidential apples"))
    lm = MagicMock(ai_enabled=True)
    lm.query_by_raw_embedding.return_value = {
        "ids": [["a1"]], "documents": [["Confidential apples"]],
        "metadatas": [[{"artifact_id": "a1", "source_id": "s1",
                        "doc_name": "one.pdf", "review_state": "unreviewed"}]],
        "distances": [[0.1]],
    }
    service = HybridRetrievalService(project_manager=pm, llm_manager=lm)
    plan = service.build_plan("apples", use_reranker=False, graph_expansion=0)
    assert service.retrieve(plan, use_cache=True)

    db.save_artifact_revision("a1", review_state="rejected")
    assert service.retrieve(plan, use_cache=True) == []
    assert service.retrieve(plan, use_cache=False) == []


def test_explicit_unknown_source_scope_does_not_search_project():
    pm = Project()
    pm.db_intelligence.upsert_artifact(artifact(text="Apples in source one"))
    service = HybridRetrievalService(project_manager=pm)
    plan = service.build_plan("apples", allowed_docs=["missing.pdf"],
                              use_embeddings=False, graph_expansion=0)
    assert service.retrieve(plan) == []


def test_failed_embeddings_do_not_report_complete_coverage():
    pm = Project()
    pm.db_intelligence.upsert_artifact(artifact())
    lm = MagicMock(ai_enabled=True)
    lm.collection = MagicMock()
    lm.get_batch_embeddings.return_value = None
    service = ArtifactEmbeddingService(project_manager=pm, llm_manager=lm)
    assert service.embed_source("s1") == 0
    assert pm.db_intelligence.get_artifact_embedding("a1") is None


def test_embedding_ledger_does_not_hide_missing_vector():
    pm = Project()
    pm.db_intelligence.upsert_artifact(artifact())
    input_hash = hashlib.sha256("embed|Original text".encode()).hexdigest()
    pm.db_intelligence.upsert_artifact_embedding("a1", {
        "source_id": "s1", "status": "complete", "model_name": "embed",
        "input_hash": input_hash, "embedding_ref_type": "chroma",
        "embedding_ref_id": "a1",
    })
    lm = MagicMock(ai_enabled=True, embedding_model="embed")
    lm.collection.get.return_value = {"ids": []}
    lm.get_batch_embeddings.return_value = None
    assert ArtifactEmbeddingService(project_manager=pm, llm_manager=lm).embed_source("s1") == 0
    lm.get_batch_embeddings.assert_called_once()


def test_import_processing_overrides_work_for_minimal_and_manual():
    pm = Project()
    policy = ProcessingPolicyService(project_manager=pm)
    source = pm.sources[0]
    policy.set_source_selection("s1", {
        "preset": "minimal", "stage_overrides": {"entities": True},
    })
    assert "entities" in policy.stages_for_source(source)
    policy.set_source_selection("s1", {
        "preset": "manual", "stage_overrides": {"dates": True},
    })
    assert "dates" in policy.stages_for_source(source)


def test_import_auto_transcription_value_is_recognized():
    pm = Project()
    policy = ProcessingPolicyService(project_manager=pm)
    source = {"id": "audio", "path": "/tmp/a.mp3", "source_type": "audio"}
    policy.set_source_selection("audio", {"transcription_policy": "auto"})
    assert policy.should_auto_transcribe(source)


def test_rejected_relation_stops_graph_expansion_and_changes_signature():
    pm = Project()
    db = pm.db_intelligence
    db.upsert_artifact(artifact(text="Origin statement"))
    db.upsert_artifact(artifact("a2", text="Unrelated neighbor"))
    db.upsert_edge(ArtifactEdgeRecord(
        edge_id="edge:one", source_artifact_id="a1", target_artifact_id="a2",
        edge_type="supports", evidence_artifact_ids=["a1"],
        metadata={"evidence_artifact_ids": ["a1"]},
    ))
    service = HybridRetrievalService(project_manager=pm)
    service.register_provider("fixture", lambda _plan: [RetrievalResult(
        artifact_id="a1", artifact_type="sentence", source_id="s1",
        exact_text="Origin statement", score=1,
    )])
    plan = service.build_plan("origin", use_embeddings=False, use_reranker=False)
    assertion_id = db.list_edge_assertions("edge:one")[0]["assertion_id"]
    assert {item.artifact_id for item in service.retrieve(plan)} == {"a1"}
    db.set_edge_assertion_review_state(assertion_id, "verified")
    assert {item.artifact_id for item in service.retrieve(plan)} == {"a1", "a2"}
    signature = db.knowledge_signature(source_ids=["s1"], artifact_families=["relation"])

    db.set_edge_assertion_review_state(assertion_id, "rejected")
    assert db.knowledge_signature(source_ids=["s1"], artifact_families=["relation"]) != signature
    assert {item.artifact_id for item in service.retrieve(plan)} == {"a1"}


def test_claims_stage_skips_ineligible_spans_and_keeps_manual_label():
    pm = Project()
    db = pm.db_intelligence
    db.upsert_artifact(artifact("active", text="Correct evidence",
                                metadata={"class_label": "evidence"}))
    db.save_artifact_revision("active", metadata={"class_label": "evidence"})
    db.upsert_artifact(artifact("rejected", text="Bad claim"))
    db.save_artifact_revision("rejected", review_state="rejected")
    db.upsert_artifact(artifact("old", text="Superseded claim", status="superseded"))
    artifacts = MagicMock()
    artifacts.get_artifacts.side_effect = lambda sid, filters: db.list_artifacts(
        source_id=sid, artifact_type=filters["artifact_type"], limit=100
    )
    artifacts.get_all_artifacts.side_effect = artifacts.get_artifacts.side_effect
    artifacts.text_input_hash.return_value = "input"
    classifier = SentenceClassifierService(model_dir="/nonexistent")
    classifier.classify = MagicMock(return_value=[{
        "label": "claim", "confidence": 0.9, "backend": "heuristic",
    }])
    producer = ClaimsProducer(pm, artifacts, classifier)
    output = producer.run(ProducerContext(
        source={"id": "s1"}, source_id="s1", stage="claims", category="document",
    )).output_ids
    assert len(output) == 1
    assert db.get_artifact(output[0])["metadata"]["argument_role"] == "evidence"
    assert db.get_artifact("active")["metadata"]["class_label"] == "evidence"
    assert classifier.classify.call_args.args[0] == ["Correct evidence"]


def test_explicit_rerun_requests_force_and_dependencies():
    scheduler = MagicMock()
    scheduler.enqueue_source.return_value = ["dependency", "requested"]
    service = SourceIntelligenceService(scheduler=scheduler)
    assert service.run_stage("s1", "claims", force=True) == "requested"
    scheduler.enqueue_source.assert_called_once_with(
        "s1", ["claims"], force_stages=["claims"], requested=True
    )


def test_final_text_budget_refuses_oversized_system_and_clips_unicode():
    import pytest

    with pytest.raises(ValueError, match="system prompt"):
        fit_text_request("short", "X" * 1900, context_limit=2048,
                         output_limit=512)
    step = LLMQueryStep()
    options = {"num_ctx": 2048, "num_predict": 512}
    clipped, notice = step._fit_query_to_context("é" * 3000, "System", options)
    assert notice
    assert len(("System\n\n" + notice + clipped).encode("utf-8")) + 512 + 256 <= 2048
    custom = MagicMock()
    custom.get_prompt.return_value = "Custom notice for {num_ctx}"
    _, edited_notice = step._fit_query_to_context("x" * 3000, "System", options, custom)
    assert edited_notice == "Custom notice for 2048"


def test_model_role_context_is_capped_by_installed_model_metadata():
    pm = Project()
    llm = MagicMock()
    llm.model_context_limit.return_value = 1536
    roles = ModelRoleService(project_manager=pm, llm_manager=llm)
    assert roles.max_context_tokens_for_model("local-small", role="main_answer_model") == 1536


def test_empty_json_injected_into_prompt_does_not_expand_entire_state():
    state = {"manifest": "{}", "unrelated": "private" * 1000}
    assert StateResolver.safe_format("Manifest: {manifest}", state) == "Manifest: {}"


def test_derived_argument_unit_is_hidden_when_parent_changes():
    pm = Project()
    db = pm.db_intelligence
    db.upsert_artifact(artifact("parent", text="Original claim",
                                metadata={"class_label": "claim"}))
    db.upsert_artifact(ArtifactRecord(
        artifact_id="unit", source_id="s1", artifact_type="argument_unit",
        storage_ref_type="source_span", storage_ref_id="parent",
        parent_artifact_id="parent", exact_text="Original claim",
        metadata={"argument_role": "claim"},
    ))
    assert is_current_artifact(db, db.get_artifact("unit"))
    db.save_artifact_revision("parent", exact_text="Corrected claim",
                              metadata={"class_label": "evidence"})
    assert not is_current_artifact(db, db.get_artifact("unit"))

    service = HybridRetrievalService(project_manager=pm)
    service.register_provider("unit", lambda _plan: [RetrievalResult(
        artifact_id="unit", artifact_type="argument_unit", source_id="s1",
        exact_text="Original claim", score=1,
    )])
    plan = service.build_plan("claim", use_embeddings=False, graph_expansion=0)
    assert all(item.artifact_id != "unit" for item in service.retrieve(plan))


def test_ollama_model_context_uses_installed_metadata():
    provider = OllamaProvider.__new__(OllamaProvider)
    provider.api_base = "http://localhost:11434/api"
    provider._context_limit_cache = {}
    response = MagicMock(status_code=200)
    response.json.return_value = {"model_info": {
        "general.architecture": "gemma3",
        "gemma3.context_length": 4096,
    }}
    with patch("core.llm_manager.requests.post", return_value=response) as post:
        assert provider.model_context_limit("small") == 4096
        assert provider.model_context_limit("small") == 4096
    post.assert_called_once()


def test_audio_plan_waits_for_transcript_completion():
    from types import SimpleNamespace

    pm = Project()
    pm.sources.append({"id": "audio", "path": "/tmp/a.mp3", "source_type": "audio"})
    pm.get_video_transcript = lambda _source_id: {}
    registry = MagicMock()
    registry.expand_dependencies.side_effect = lambda stages, _category: stages
    scheduler = IntelligenceScheduler(project_manager=pm, stage_registry=registry)
    scheduler.enqueue_stage = MagicMock(return_value="job")
    scheduler.enqueue_source("audio", ["source_registered", "transcript", "claims"])
    scheduler.enqueue_stage.assert_called_once_with(
        "audio", "source_registered", is_background=True, priority=60, force=False
    )

    pm.get_video_transcript = lambda _source_id: {"segments": [{"text": "Hello"}]}
    scheduler.enqueue_stage.reset_mock()
    scheduler.enqueue_source("audio", ["source_registered", "transcript", "claims"])
    assert [call.args[1] for call in scheduler.enqueue_stage.call_args_list] == [
        "source_registered", "transcript", "claims"
    ]
    facade = SimpleNamespace(
        artifact_service=MagicMock(), scheduler=MagicMock()
    )
    video_status(facade, SimpleNamespace(name="TRANSCRIPTION_COMPLETED"),
                 SimpleNamespace(source_id="audio"))
    facade.scheduler.enqueue_source.assert_called_once_with("audio")


def test_import_transcription_choice_applies_before_source_settings_are_saved():
    from types import SimpleNamespace
    from core.events.domains.document_events import SourceEvent
    from core.services.document.video_transcription_service import VideoTranscriptionService

    service = VideoTranscriptionService.__new__(VideoTranscriptionService)
    service.processing_policy_service = MagicMock()
    service.processing_policy_service.should_auto_transcribe.return_value = False
    service.start_transcription = MagicMock()
    payload = SimpleNamespace(
        source_id="audio", path="/tmp/a.mp3", source_type="audio",
        context={"processing_selection": {"transcription_policy": "always"}},
    )
    service._on_source_added(SourceEvent.ADDED, payload)
    service.start_transcription.assert_called_once_with("audio", "/tmp/a.mp3")


def test_an_oversized_request_keeps_the_question_at_its_end():
    query = "History\n--- DOCUMENT CONTEXT ---\n" + "\n".join(f"passage {i} " + "x" * 80 for i in range(200)) \
        + "\n\nUser: what are some important precedents"
    clipped, changed = fit_text_request(query, "System", context_limit=2048, output_limit=512)
    assert changed and clipped.startswith("History") and clipped.endswith("User: what are some important precedents")
    assert "shortened here" in clipped and len(("System" + clipped).encode()) + 512 + 256 <= 2048
