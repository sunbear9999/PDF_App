"""Retrieval regressions found by Find Evidence on a real project (2026-12-22).

- Vectors stored as "model:latest" were all dropped when the active model was named without
  the tag, so meaning search silently returned nothing.
- Entity-anchored context lookup used a correlated EXISTS that rescanned every mention per
  candidate sentence; it must return the same rows from a single read of the mentions.
"""
from core.models.intelligence_models import ArtifactQuery, RetrievalPlan
from core.services.intelligence import retrieval_vectors as V
from tests.services.test_workspace_send import _project


class _Llm:
    embedding_model = "nomic-embed-text"


def _raw(model_name):
    return {"ids": [["a1"]], "documents": [["A passage about compute."]], "distances": [[0.2]],
            "metadatas": [[{"artifact_id": "a1", "artifact_type": "sentence", "model_name": model_name}]]}


def test_vectors_tagged_latest_match_the_untagged_active_model():
    plan = RetrievalPlan(query="compute")
    assert len(V._vector_results(_Llm(), None, plan, _raw("nomic-embed-text:latest"))) == 1
    assert len(V._vector_results(_Llm(), None, plan, _raw("nomic-embed-text"))) == 1
    assert V._vector_results(_Llm(), None, plan, _raw("other-embedder:latest")) == []


def test_entity_contexts_returns_each_mentioned_sentence_once():
    pm, _service = _project(mentions=13)
    rows = pm.db_intelligence.entity_contexts(["ada"], ArtifactQuery(artifact_types=["sentence"]), 50)
    assert sorted(row["artifact_id"] for row in rows) == sorted(f"sent{i}" for i in range(13))
    assert pm.db_intelligence.entity_contexts(["rcv"], ArtifactQuery(artifact_types=["sentence"]), 50) == []
    assert len(pm.db_intelligence.entity_contexts(["ada"], ArtifactQuery(artifact_types=["sentence"]), 5)) == 5
