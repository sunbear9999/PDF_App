"""Meaning search over unindexed sources raises one toast per source, with an Index now action."""
import pytest
from PySide6.QtCore import QObject, Signal

from core.backends.embedding_errors import EmbeddingServerUnavailable
from core.models.intelligence_models import ArtifactRecord, StageSpec
from core.services.intelligence.index_coverage import MISFIT_KEY, NOTICE_KEY, REINDEX_ACTION, IndexCoverageMonitor
from core.services.intelligence.stage_notices import RETRY_ACTION, StageFailureNotices
from core.services.intelligence.vector_fit import IndexDoesNotFit
from core.services.intelligence.vector_similarity import query_embedding
from core.services.notifications import NotificationService
from tests.services.intelligence.vector_fakes import FakeLLM, Project


class Bus(QObject):
    plugin_notification_requested = Signal(str, str, int)
    notification_requested = Signal(object)


class Scheduler:
    def __init__(self):
        self.listeners, self.queued = [], []

    def add_stage_listener(self, callback):
        self.listeners.append(callback)

    def enqueue_source(self, source_id, **kwargs):
        self.queued.append((source_id, kwargs))
        return [1]


class Stages:
    def get(self, stage_id):
        return {"embeddings": StageSpec(id="embeddings", producer_version="2.0", label="Embeddings")}.get(stage_id)


def _sentences(pm, source, count):
    for i in range(count):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=f"{source}-{i}", source_id=source, artifact_type="sentence", storage_ref_type="test",
            storage_ref_id=f"{source}-{i}", exact_text=f"sentence {i}", locator={"page": 1}))


def _embed(pm, source, count):
    for i in range(count):
        pm.db_intelligence.upsert_artifact_embedding(f"{source}-{i}", {
            "source_id": source, "embedding_ref_type": "chroma", "embedding_ref_id": f"{source}-{i}",
            "status": "complete", "model_role": "embedding_model", "model_name": "nomic-embed-text"})


def _setup():
    pm = Project(sources=("s1", "s2", "s3"))
    for source in ("s1", "s2", "s3"):
        _sentences(pm, source, 20)
    _embed(pm, "s2", 5)                                   # a run that stopped part way
    _embed(pm, "s3", 20)
    pm.db_intelligence.record_stage_run("r-old", {"source_id": "s3", "stage": "embeddings", "status": "complete",
                                                  "producer_version": "1.0", "finished_at": "2026-01-01"})
    bus = Bus()
    shown = []
    bus.notification_requested.connect(shown.append)
    notifications = NotificationService(bus, persist=False)
    notifications.presenter_ready()
    scheduler, llm = Scheduler(), FakeLLM()
    monitor = IndexCoverageMonitor(pm, llm, scheduler, Stages(), notifications)
    return pm, llm, scheduler, notifications, monitor, shown


def test_one_grouped_notice_names_each_state_once_and_index_now_queues_embeddings():
    pm, _llm, scheduler, notifications, monitor, shown = _setup()
    found = monitor.check(None)
    assert found == {"s1": "unindexed", "s2": "partial", "s3": "outdated"}
    notice = shown[-1]
    assert notice.key == NOTICE_KEY and notice.can_silence and notice.level == "warning"
    assert "3 sources (s1.pdf, s2.pdf, s3.pdf)" in notice.message and "exact words" in notice.message
    assert monitor.check(None) == {} and len(shown) == 1         # once per source and state
    notifications._call(REINDEX_ACTION, notifications._actions[REINDEX_ACTION].callback, notice.action.payload)
    assert [sid for sid, _ in scheduler.queued] == ["s1", "s2", "s3"]
    assert scheduler.queued[0][1] == {"stages": ["embeddings"], "force_stages": ["embeddings"]}
    assert "Indexing queued for 3" in shown[-1].message


def test_scoped_searches_check_only_their_sources_and_a_finished_run_re_arms():
    pm, _llm, scheduler, _n, monitor, shown = _setup()
    assert monitor.check(["s3"]) == {"s3": "outdated"}
    assert "similarity scores are less reliable" in shown[-1].message
    pm.db_intelligence.record_stage_run("r-new", {"source_id": "s3", "stage": "embeddings", "status": "complete",
                                                  "producer_version": "2.0", "finished_at": "2026-12-01"})
    scheduler.listeners[0]("s3", "embeddings", "complete")
    assert monitor.check(["s3"]) == {}                              # now current: remembered as fine
    _embed(pm, "s1", 20)
    assert monitor.check(["s1"]) == {}


def test_ai_off_says_so_once_and_a_failed_embedding_call_is_reported():
    _pm, llm, _s, _n, monitor, shown = _setup()
    llm.ai_enabled = False
    monitor.note_search(["s1"])
    monitor.note_search(["s1"])
    assert len(shown) == 1 and shown[0].action.label == "Open AI Setup"
    monitor.search_failed(ConnectionError("Ollama is not running"))
    assert "Ollama is not running" in shown[-1].message


def test_a_model_that_is_not_running_is_said_in_plain_words():
    *_rest, monitor, shown = _setup()
    monitor.search_failed(EmbeddingServerUnavailable("HTTPConnectionPool(host='127.0.0.1', port=11434): Max retries"))
    assert "did not answer" in shown[-1].message and "HTTP" not in shown[-1].message


def test_a_failed_stage_names_the_source_and_error_and_retry_requeues_it():
    pm, _llm, scheduler, notifications, _m, shown = _setup()
    pm.db_intelligence.upsert_stage_status("s1", "embeddings", {"status": "failed", "error_text": "model missing"})
    notices = StageFailureNotices(pm, scheduler, Stages(), notifications)
    assert notices.announce("s1", "embeddings")
    notice = shown[-1]
    assert notice.message.startswith("Embeddings failed for “s1.pdf”: model missing")
    assert notice.action.action_id == RETRY_ACTION
    assert not notices.announce("s2", "embeddings")                 # one per stage per minute
    notifications._call(RETRY_ACTION, notifications._actions[RETRY_ACTION].callback, notice.action.payload)
    assert scheduler.queued[-1] == ("s1", {"stages": ["embeddings"], "force_stages": ["embeddings"]})
    before = len(shown)
    scheduler.listeners[-1]("s1", "embeddings", "cancelled")       # cancellations are not announced
    assert len(shown) == before


def test_every_vector_search_goes_through_the_coverage_check():
    from core.models.intelligence_models import RetrievalPlan
    from core.services.intelligence import index_coverage, retrieval_vectors
    pm, llm, _s, _n, monitor, shown = _setup()
    llm.ai_enabled = False
    previous = index_coverage._monitor
    index_coverage.install(monitor)
    try:
        assert retrieval_vectors._vector_search(llm, pm.db_intelligence, [], None, RetrievalPlan(query="gold"), 5) == []
    finally:
        index_coverage.install(previous)
    assert shown and "embedding model" in shown[-1].message


def test_index_now_counts_a_hand_off_to_the_qt_thread_as_queued():
    """Off the Qt thread the scheduler returns no jobs and creates them later on the Qt thread."""
    pm, _llm, scheduler, notifications, monitor, shown = _setup()

    def hand_off(source_id, **kwargs):
        scheduler.queued.append((source_id, kwargs))
        scheduler._jobs_by_key[(source_id, "embeddings")] = object()
        return []

    scheduler._jobs_by_key = {}
    scheduler.enqueue_source = hand_off
    assert monitor.reindex(["s1", "s2", "gone"]) == 2
    notices = StageFailureNotices(pm, scheduler, Stages(), notifications)
    notices._retry({"source_id": "s3", "stage": "embeddings"})
    assert "queued again" in shown[-1].message
    scheduler._jobs_by_key.clear()
    scheduler.enqueue_source = lambda source_id, **kwargs: []      # paused source / disabled stage
    assert monitor.reindex(["s1"]) == 0


def _indexed(llm, count=9):
    texts = [f"Shaded streets were cooler than open squares in survey number {n}" for n in range(count)]
    llm.collection.upsert([f"p{n}" for n in range(count)], llm.get_batch_embeddings(texts), texts,
                          [{"model_name": "nomic-embed-text:latest"}] * count)


def test_an_index_from_the_same_model_is_checked_once_and_then_searched():
    llm = FakeLLM()
    query_embedding(llm, "shade")                         # an empty index says nothing, so it is asked again
    _indexed(llm)
    query_embedding(llm, "shade")
    asked = len(llm.embedded)
    assert query_embedding(llm, "trees") and len(llm.embedded) == asked


def test_an_index_from_another_copy_of_the_model_is_explained_and_not_searched():
    pm, llm, scheduler, notifications, monitor, shown = _setup()
    _indexed(llm)
    original = llm.get_batch_embeddings
    llm.get_batch_embeddings = lambda texts: [vector[::-1] for vector in original(texts)]
    for _ in range(2):                                    # never remembered as fine
        with pytest.raises(IndexDoesNotFit, match="does not match your copy"):
            query_embedding(llm, "shade")
    try:
        query_embedding(llm, "shade")
    except IndexDoesNotFit as error:
        monitor.search_failed(error)
    notice = shown[-1]
    assert notice.key == MISFIT_KEY and "exact words only" in notice.message
    monitor._reindex_action(notice.action.payload)
    assert [source for source, _options in scheduler.queued] == ["s1", "s2", "s3"]
    assert pm.db_intelligence.count_artifact_embeddings() == 0      # nothing foreign is reused


def test_vectors_made_before_task_prefixes_still_fit():
    llm = FakeLLM()
    _indexed(llm)
    prefixed = llm.get_batch_embeddings
    llm.get_batch_embeddings = lambda texts: [[1.0] + [0.0] * 31 if text.startswith("search_document") else vector
                                              for text, vector in zip(texts, prefixed(texts))]
    assert query_embedding(llm, "shade")
