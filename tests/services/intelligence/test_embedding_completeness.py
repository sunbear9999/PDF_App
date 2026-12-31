"""Long, refused and lost passages: nothing is cut silently and "complete" is read back from the index."""
from types import SimpleNamespace

import pytest
import requests

from core import llm_manager as llm_module
from core.backends.embedding_errors import EmbeddingError, EmbeddingServerUnavailable, EmbeddingTextTooLong, refused
from core.llm_manager import LocalLLMManager, OllamaProvider
from core.models.intelligence_models import ArtifactRecord, RetrievalPlan
from core.models.producer_contract import ProducerContext
from core.services.ai import embedding_batches as batches
from core.services.intelligence import retrieval_vectors, vector_parts
from core.services.intelligence.artifact_embedding_service import ArtifactEmbeddingService
from core.services.intelligence.producers.extraction_producers import EmbeddingProducer
from core.services.intelligence.vector_similarity import cosine_for_ids
from core.services.knowledge.evidence_candidates import _matched_text
from tests.services.intelligence.vector_fakes import FakeCollection, FakeLLM, Project, letters_vector

LIMIT = 3000
LONG = " ".join(f"Sentence number {word} about streets." for word in ("alpha",) * 120) + " The quokka jumps at dusk."


class Server(FakeLLM):
    """Refuses what is over LIMIT characters, as Ollama does with ``truncate: false``."""
    def __init__(self, poison=""):
        super().__init__()
        self.poison, self.requests, self.down = poison, [], 0

    def embedding_token_limit(self):
        return LIMIT // 2 + 500          # the first cut is still too long: parts must be halved again

    def get_batch_embeddings(self, texts):
        self.requests.append(len(texts))
        if self.down:
            self.down -= 1
            raise EmbeddingServerUnavailable("timed out")
        if any(len(text) > LIMIT for text in texts):
            raise EmbeddingTextTooLong("the input length exceeds the context length")
        if self.poison and any(self.poison in text for text in texts):
            raise EmbeddingError("strange characters")
        return [letters_vector(text) for text in texts]


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(batches.time, "sleep", lambda _seconds: None)


def project(texts):
    pm = Project()
    pm.db_intelligence.upsert_artifacts([
        ArtifactRecord(artifact_id=identity, source_id="s1", artifact_type="block", storage_ref_type="x", storage_ref_id=identity,
                       exact_text=text, locator={"page": 1, "char_start": 100, "char_end": 100 + len(text)})
        for identity, text in texts.items()])
    return pm


def many(count=70, **extra):
    return {**{f"b{i}": f"Passage {i} on parks." for i in range(count)}, **extra}


def test_one_too_long_text_no_longer_costs_its_batch_and_its_end_is_found():
    llm, pm = Server(), project(many(long=LONG))
    report = ArtifactEmbeddingService(pm, llm).index_source("s1")
    assert report.complete and (report.eligible, report.made, report.in_parts) == (71, 71, 1)
    parts = sorted((r["metadata"] for r in llm.collection.rows.values() if r["metadata"]["artifact_id"] == "long"), key=lambda m: m["part"])
    assert len(parts) > 2 and {m["parts"] for m in parts} == {len(parts)}
    assert parts[0]["part_start"] == 0 and parts[-1]["part_end"] == len(LONG)
    assert all(later["part_start"] <= earlier["part_end"] for earlier, later in zip(parts, parts[1:]))     # no gap
    assert parts[-1]["end"] == 100 + len(LONG)
    best = llm.collection.query([letters_vector("the quokka jumps at dusk")], 1, where={"artifact_id": "long"})
    assert best["metadatas"][0][0]["part"] == len(parts) - 1


def test_search_returns_a_long_item_once_with_the_matching_part():
    llm, pm = Server(), project({"long": LONG, "b": "Parks are green."})
    ArtifactEmbeddingService(pm, llm).index_source("s1")
    raw = llm.collection.query([letters_vector("quokka jumps dusk")], 10)
    assert len(raw["ids"][0]) > 3
    collapsed = vector_parts.collapse(raw)
    assert sorted(collapsed["ids"][0]) == ["b", "long"] and len(collapsed["documents"][0]) == 2
    long = next(r for r in retrieval_vectors._vector_results(llm, pm.db_intelligence, RetrievalPlan(query="q"), collapsed)
                if r.artifact_id == "long")
    first, last = long.metadata["matched_range"]
    assert LONG[first:last] == long.exact_text and "quokka" in long.exact_text
    assert _matched_text(SimpleNamespace(exact_text=LONG, metadata=long.metadata)) == long.exact_text
    scores = cosine_for_ids(llm.collection, letters_vector("quokka"), raw["ids"][0])
    assert set(scores) == {"b", "long"}


def test_a_refused_text_is_named_and_the_others_are_kept():
    llm, pm = Server(poison="zebra"), project(many(bad="The zebra passage."))
    report = ArtifactEmbeddingService(pm, llm).index_source("s1")
    assert not report.complete and report.missing == ["bad"] and len(llm.collection.rows) == 70
    assert "1 of 71 passages" in report.problem() and "strange characters" in report.problem()
    context = SimpleNamespace(source_id="s1", cancel_check=lambda: False, raise_if_cancelled=lambda: None, producer_version="2.1")
    with pytest.raises(RuntimeError, match="bad: strange characters"):
        EmbeddingProducer(llm, ArtifactEmbeddingService(pm, llm), None).run(context)
    llm.poison, llm.requests = "", []
    assert ArtifactEmbeddingService(pm, llm).index_source("s1").complete and llm.requests == [1]     # only the missing one


def test_a_busy_server_is_tried_again_and_a_dead_one_is_reported_at_once():
    llm, pm = Server(), project(many(3))
    llm.down = 2
    assert ArtifactEmbeddingService(pm, llm).index_source("s1").complete and len(llm.requests) == 3
    other = Server()
    other.down = 99
    with pytest.raises(EmbeddingServerUnavailable, match="timed out"):
        ArtifactEmbeddingService(project(many()), other).index_source("s1")
    assert len(other.requests) == batches.RETRIES + 1       # not once per passage


def test_too_few_vectors_and_a_broken_model_do_not_look_complete():
    llm = Server()
    llm.get_batch_embeddings = lambda texts: [letters_vector(t) for t in texts[1:]]
    with pytest.raises(EmbeddingError, match="0 vectors for 1"):
        ArtifactEmbeddingService(project(many()), llm).index_source("s1")


@pytest.mark.parametrize("lost", ["b3", "long", "long#part1"])
def test_vectors_lost_from_the_index_are_noticed_and_made_again(lost):
    llm, pm = Server(), project(many(5, long=LONG))
    service = ArtifactEmbeddingService(pm, llm)
    service.index_source("s1")
    assert service.coverage("s1").complete
    llm.collection.delete([lost])
    assert service.coverage("s1").missing == [vector_parts.item_id(lost)]     # the ledger still says complete
    assert service.index_source("s1").complete and service.coverage("s1").complete


def test_shorter_or_removed_long_texts_leave_no_parts_behind():
    llm, pm = Server(), project({"long": LONG, "b": "Parks."})
    service = ArtifactEmbeddingService(pm, llm)
    service.index_source("s1")
    pm.db_intelligence.save_artifact_revision("long", exact_text="Now it is short.")
    assert service.index_source("s1").complete
    assert sorted(llm.collection.rows) == ["b", "long"] and "parts" not in llm.collection.rows["long"]["metadata"]


def test_only_long_vectors_from_older_versions_are_made_again():
    llm = Server()
    llm.embedding_token_limit = lambda: 40          # 80 characters surely fit
    pm = project({"short": "Parks.", "middle": "A passage about trees and shade. " * 4})
    service = ArtifactEmbeddingService(pm, llm)
    service.index_source("s1")
    for row in llm.collection.rows.values():
        row["metadata"].pop("split_version")        # as written before 2.1
    llm.embedded, llm.requests = [], []
    assert service.index_source("s1").complete and llm.requests == [1]
    assert service.index_source("s1").complete and llm.requests == [1]


def test_split_covers_every_character_at_sentence_ends():
    for text in (LONG, "x" * 9000, "word " * 2000, "Ein Satz. " * 700):
        parts = batches.split_text(text, 1000)
        assert parts[0].start == 0 and parts[-1].end == len(text) and all(len(p.text) <= 1000 for p in parts)
        assert all(a.end >= b.start and b.start > a.start for a, b in zip(parts, parts[1:]))
        assert all(text[p.start:p.end] == p.text for p in parts)
    assert all(p.text.rstrip().endswith(".") for p in batches.split_text(LONG, 1000))


def test_a_long_query_uses_all_of_its_text():
    llm = Server()
    vector = batches.one_vector_each(llm.get_batch_embeddings, ["short", LONG], token_limit=1500)[1]
    assert len(vector) == 32 and sum(v * v for v in vector) > 0
    with pytest.raises(EmbeddingError):
        batches.one_vector_each(Server(poison="zebra").get_batch_embeddings, ["zebra"])


@pytest.mark.parametrize("status,text,kind", [
    (400, '{"error":"the input length exceeds the context length"}', EmbeddingTextTooLong),
    (500, "input is too large to process. increase the physical batch size", EmbeddingTextTooLong),
    (400, "input (2100 tokens) is larger than the max context size (2048 tokens)", EmbeddingTextTooLong),
    (503, "Loading model", EmbeddingServerUnavailable), (404, 'model "x" not found', EmbeddingError)])
def test_answers_are_understood(status, text, kind):
    assert type(refused(status, text)) is kind


def test_ollama_is_asked_not_to_cut_and_gets_the_models_own_window(monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append((url.rsplit("/", 1)[1], json))
        if url.endswith("/show"):
            return SimpleNamespace(status_code=200, json=lambda: {"model_info": {"nomic-bert.context_length": 2048}})
        return SimpleNamespace(status_code=200, text="", json=lambda: {"embeddings": [[1.0]] * len(json["input"])})
    monkeypatch.setattr(llm_module.requests, "post", post)
    provider = OllamaProvider.__new__(OllamaProvider)
    provider.api_base, provider._context_limit_cache = "http://127.0.0.1:1/api", {}
    provider._init_residency()
    assert provider.embed_batch(["a", "b"]) == [[1.0], [1.0]]
    route, body = sent[-1]
    assert route == "embed" and body["truncate"] is False and body["options"] == {"num_ctx": 2048}
    monkeypatch.setattr(llm_module.requests, "post", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("refused")))
    with pytest.raises(EmbeddingServerUnavailable):
        provider.embed_batch(["a"])


def test_the_real_index_stores_filters_and_collapses_parts(tmp_path):
    import chromadb
    from chromadb.config import Settings
    llm, pm = Server(), project({"long": LONG, "b": "Parks are green."})
    client = chromadb.PersistentClient(path=str(tmp_path / "index"), settings=Settings(anonymized_telemetry=False))
    llm.collection = client.get_or_create_collection("pdf_workspace")
    service = ArtifactEmbeddingService(pm, llm)
    assert service.index_source("s1").complete and service.coverage("s1").complete
    manager = LocalLLMManager.__new__(LocalLLMManager)
    manager.collection, manager._rag_sources, manager._query_interceptors = llm.collection, {}, []
    found = manager.query_by_raw_embedding(letters_vector("quokka jumps dusk"), n_results=10)
    assert sorted(found["ids"][0]) == ["b", "long"]
    llm.collection.delete(ids=["long#part1"])
    assert service.coverage("s1").missing == ["long"]


def test_the_default_tag_does_not_make_an_indexed_project_look_unindexed():
    from core.services.intelligence.index_coverage import _embedded_counts
    from core.services.intelligence.reading_list.vector_coverage import missing_vectors
    llm, pm = Server(), project(many(20))
    llm.embedding_model = "nomic-embed-text:latest"
    ArtifactEmbeddingService(pm, llm).index_source("s1")
    llm.embedding_model, llm.requests = "nomic-embed-text", []         # another computer's setting
    db = pm.db_intelligence
    assert ArtifactEmbeddingService(pm, llm).index_source("s1").complete and llm.requests == []
    assert missing_vectors(db, None, "nomic-embed-text") == {} and _embedded_counts(db, "nomic-embed-text") == {"s1": 20}
    assert missing_vectors(db, None, "other-model") == {"s1": 20}
    llm.embedding_model = "other-model"
    ArtifactEmbeddingService(pm, llm).index_source("s1")
    assert sum(llm.requests) == 20
