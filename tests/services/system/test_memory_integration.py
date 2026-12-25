"""Consumers, admission control and shared helpers wired into the memory manager."""
import time
from types import SimpleNamespace

from core.engine.process_manager import MAX_MEMORY_HOLD_S, WAITING_FOR_MEMORY, ProcessRegistry
from core.models.memory_models import Pressure
from core.services.extraction.language_feature_service import LanguageFeatureService
from core.services.intelligence.onnx_text_runtime import LazyOnnxSession
from core.services.system.memory_consumers import register_core_consumers
from core.utils.bounded_cache import BoundedCache
from tests.services.system.test_memory_manager_service import GB, _service


class _Runner:
    def __init__(self):
        self.started = 0
        self.job = None

    def start(self):
        self.started += 1

    def isRunning(self):
        return False

    def metaObject(self):
        return SimpleNamespace(methodCount=lambda: 0)


def test_background_jobs_wait_while_critical_and_run_anyway(tmp_path, monkeypatch):
    service, _ = _service(tmp_path, monkeypatch, [0.5])     # 6% free → critical
    service.sample()
    assert service.snapshot().pressure == Pressure.CRITICAL.value
    registry = ProcessRegistry()
    registry.admission = service.admit_job
    background, user = _Runner(), _Runner()
    job = registry.enqueue_runner(background, "Intelligence", metadata={"is_background": True})
    assert background.started == 0 and job.status == WAITING_FOR_MEMORY
    registry.run_anyway(job.id)
    assert background.started == 1
    registry.complete_job(job.id)
    registry.enqueue_runner(user, "Answer question", metadata={"is_background": False})
    assert user.started == 1                                  # user work is never held


def test_held_jobs_start_after_the_safety_timeout(monkeypatch):
    registry = ProcessRegistry()
    registry.admission = lambda _job: False
    runner = _Runner()
    job = registry.enqueue_runner(runner, "Intelligence", metadata={"is_background": True})
    assert runner.started == 0
    job.held_since = time.monotonic() - MAX_MEMORY_HOLD_S - 1
    registry._process_next()
    assert runner.started == 1


def test_express_jobs_are_capped_and_start_as_others_finish():
    registry = ProcessRegistry()
    registry.express_limit = lambda: 1
    first, second = _Runner(), _Runner()
    job_one = registry.enqueue_runner(first, "OCR", is_express=True)
    job_two = registry.enqueue_runner(second, "Vision", is_express=True)
    assert (first.started, second.started) == (1, 0) and job_two.status == WAITING_FOR_MEMORY
    registry.complete_job(job_one.id)
    assert second.started == 1


def test_local_models_release_and_reload_on_demand(tmp_path):
    language = LanguageFeatureService()
    language._nlp = SimpleNamespace(meta={"name": "core_web_md"})
    language._load_attempted = True
    assert language.memory_bytes() > 0
    assert language.release() > 0 and language._nlp is None and not language._load_attempted
    (tmp_path / "model.onnx").write_bytes(b"x" * 1000)
    (tmp_path / "tokenizer.json").write_text("{}")
    runtime = LazyOnnxSession(str(tmp_path))
    runtime.session, runtime._attempted = object(), True
    assert runtime.memory_bytes() == 1600
    assert runtime.release() == 1600 and runtime.session is None and not runtime._attempted


def test_core_consumers_are_registered(tmp_path, monkeypatch):
    service, _ = _service(tmp_path, monkeypatch, [4])
    language = LanguageFeatureService()
    core = SimpleNamespace(
        extraction_cache=SimpleNamespace(memory_estimate=lambda: 10, clear_memory=lambda _l=None: 10),
        project_manager=SimpleNamespace(open_docs_bytes=lambda: 5),
        language_feature_service=language,
        cross_encoder_reranker=SimpleNamespace(runtime=LazyOnnxSession(str(tmp_path))),
    )
    register_core_consumers(service, core)
    ids = {item.id for item in service.registry.all()}
    assert {"extraction_cache", "pdf_documents", "spacy", "onnx:reranker"} <= ids
    # Never released: the viewer draws from these handles.
    assert service.registry.get("pdf_documents").priority < 0


def test_bounded_cache_limits_entries_and_bytes():
    cache = BoundedCache(3)
    for key in "abcd":
        cache[key] = key
    assert "a" not in cache and len(cache) == 3
    sized = BoundedCache(10, max_bytes=10, sizeof=len)
    assert sized.set("x", "12345") and sized.set("y", "123456")
    assert "x" not in sized and sized.bytes == 6
    assert sized.set("z", "x" * 11) is False
