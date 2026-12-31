"""Embedding task prefixes, bibliography titles in the index, and true cosine."""
import sqlite3
from unittest.mock import MagicMock

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.registries.embedding_profile_registry import (
    EmbeddingProfile, EmbeddingProfileRegistry, default_registry, profile_for,
)
from core.services.intelligence.artifact_embedding_service import ArtifactEmbeddingService
from core.services.intelligence.embedding_identity import embedding_input_hash, embedding_text
from core.services.intelligence import vector_similarity as vs
from tests.services.intelligence.vector_fakes import FakeCollection


class _Project:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()

    def list_sources(self, include_removed=False):
        return [{"id": "s1", "path": "/tmp/one.pdf", "title": "one.pdf", "source_type": "pdf"}]


def test_nomic_gets_task_prefixes_and_other_models_get_none():
    nomic = profile_for("nomic-embed-text:latest")
    # Uncased vocabulary: capitals reached Ollama as [UNK], so names collided.
    assert nomic.document("Crow Tribe") == "search_document: crow tribe"
    assert nomic.query("RCV") == "search_query: rcv"
    plain = profile_for("all-minilm")
    assert plain.document("RCV") == "RCV" and plain.digest() == ""


def test_prefix_changes_vector_identity_only_for_prefixed_models():
    row = {"exact_text": "Ranked choice voting raised turnout.", "metadata": {}, "locator": {}}
    import hashlib, json
    legacy = hashlib.sha256(json.dumps({"model": "all-minilm", "text": row["exact_text"], "metadata": {},
                                        "locator": {}, "section_path": []}, sort_keys=True).encode()).hexdigest()
    assert embedding_input_hash("all-minilm", row) == legacy          # no needless re-embed
    assert embedding_input_hash("nomic-embed-text", row) != embedding_input_hash("other", row)


def test_plugin_profile_overrides_and_is_validated():
    registry = EmbeddingProfileRegistry()
    registry.register(EmbeddingProfile("a", "e5", query_prefix="query: ", document_prefix="passage: "))
    registry.register(EmbeddingProfile("b", "e5-large", query_prefix="q: "))
    assert registry.resolve("multilingual-e5-large").id == "b"
    assert registry.resolve("unknown").id == "plain"
    with pytest.raises(ValueError):
        registry.register(EmbeddingProfile("", "x"))


def test_bibliography_entries_are_embedded_by_title_with_document_prefix():
    pm = _Project()
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="c1", source_id="s1", artifact_type="citation_entry", storage_ref_type="x",
        storage_ref_id="c1", exact_text="Smith, J. 2019. Ranked choice voting and turnout. Journal 4: 1-20.",
        metadata={"title": "Ranked choice voting and turnout"}))
    lm = MagicMock(ai_enabled=True, embedding_model="nomic-embed-text")
    lm.collection = FakeCollection()
    lm.get_batch_embeddings.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    service = ArtifactEmbeddingService(project_manager=pm, llm_manager=lm)
    assert service.embed_source("s1") == 1
    assert lm.get_batch_embeddings.call_args[0][0] == ["search_document: ranked choice voting and turnout"]
    assert lm.collection.rows["c1"]["document"] == "Ranked choice voting and turnout"
    assert embedding_text(pm.db_intelligence.get_artifact("c1")) == "Ranked choice voting and turnout"


def test_query_embedding_prefers_prefixed_query_and_falls_back():
    manager = MagicMock()
    manager.get_query_embedding.return_value = [0.5, 0.5]
    assert vs.query_embedding(manager, "turnout") == [0.5, 0.5]
    legacy = MagicMock(spec=["get_embedding"])
    legacy.get_embedding.return_value = [1.0]
    assert vs.query_embedding(legacy, "turnout") == [1.0]


def test_cosine_reads_stored_vectors():
    collection = MagicMock()
    collection.get.return_value = {"ids": ["a", "b"], "embeddings": [[1.0, 0.0], [0.0, 2.0]]}
    scores = vs.cosine_for_ids(collection, [1.0, 1.0], ["a", "b", "a"])
    assert scores["a"] == pytest.approx(0.7071, abs=1e-4)
    assert scores["b"] == pytest.approx(0.7071, abs=1e-4)
    assert vs.cosine([1, 0], [0, 1]) == 0.0 and vs.cosine([], []) == 0.0


def test_default_registry_has_builtin_nomic_profile():
    assert any(profile.id == "nomic_embed_text" for profile in default_registry().all())


def test_plugin_profiles_are_removed_with_their_plugin():
    registry = EmbeddingProfileRegistry()
    registry.register(EmbeddingProfile("p.x", "bge", query_prefix="Represent: ", plugin_id="p"))
    assert registry.resolve("bge-small").id == "p.x"
    registry.remove_by_plugin("p")
    assert registry.resolve("bge-small").id == "plain"
