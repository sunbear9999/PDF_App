"""Stages queued from a background thread (adding a source, Run missing) must still finish."""
import threading
import time
from unittest.mock import MagicMock

from PySide6.QtCore import QCoreApplication, QThread
from PySide6.QtWidgets import QApplication

from core.registries.intelligence_stage_registry import IntelligenceStageRegistry, builtin_stage_specs
from core.services.intelligence.intelligence_scheduler import IntelligenceScheduler
from tools.extraction_eval.pipeline_run import _memory_project
from core.db.intelligence_db import IntelligenceDB
from core.services.intelligence.artifact_service import ArtifactService


class _Registry:
    """Starts each runner at once, like ProcessManager does for a free queue."""

    def __init__(self):
        self.threads = []

    def enqueue_runner(self, runner, job_name, job_type="Agent", is_express=False, metadata=None):
        self.threads.append(QThread.currentThread())
        job = MagicMock(id=f"job-{metadata['stage']}", source_id=metadata["source_id"], stage=metadata["stage"])
        runner.job = job
        runner.start()
        return job

    def complete_job(self, _job_id):
        pass


def _shared_project():
    """Like the app's project: one connection used from several threads behind the write lock."""
    import sqlite3
    from types import SimpleNamespace
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False),
                         list_sources=lambda **_: [], get_metadata=lambda *_a, **_k: None)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    return pm


def _scheduler(registry):
    pm = _shared_project()
    stages = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        stages.register(spec)
    scheduler = IntelligenceScheduler(process_registry=registry, project_manager=pm,
                                      artifact_service=ArtifactService(pm), stage_registry=stages)
    scheduler._is_stage_current = lambda *_a, **_k: False
    scheduler.run_stage_now = lambda source_id, stage, **_k: {"source_id": source_id, "stage": stage,
                                                              "status": "complete", "error": "", "output_artifact_ids": []}
    return pm, scheduler


def _wait(condition, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end and not condition():
        QCoreApplication.processEvents()
        time.sleep(0.01)
    return condition()


def test_a_stage_queued_from_a_background_thread_is_created_on_the_qt_thread_and_finishes():
    app = QApplication.instance() or QApplication([])
    registry = _Registry()
    pm, scheduler = _scheduler(registry)
    worker = threading.Thread(target=lambda: scheduler.enqueue_stage("src", "source_registered", force=True))
    worker.start()
    worker.join()
    status = lambda: (pm.db_intelligence.get_stage_statuses("src").get("source_registered") or {}).get("status")
    assert _wait(lambda: status() == "complete"), status()
    assert registry.threads == [app.thread()]
    assert scheduler.live_stage_keys() == []


def test_a_job_cancelled_while_handing_off_is_never_created():
    QApplication.instance() or QApplication([])
    registry = _Registry()
    _, scheduler = _scheduler(registry)
    worker = threading.Thread(target=lambda: scheduler.enqueue_stage("src", "source_registered", force=True))
    worker.start()
    worker.join()
    scheduler.on_project_closing()
    _wait(lambda: False, 0.2)
    assert registry.threads == []


def test_opening_a_project_marks_leftover_queued_and_running_stages_interrupted():
    pm = _memory_project()
    db = pm.db_intelligence
    for stage, status in (("entities", "running"), ("dates", "queued"), ("tables", "complete"), ("claims", "queued")):
        db.upsert_stage_status("src", stage, {"status": status})
    count = db.interrupt_unfinished_stages("9999", "Interrupted", live={("src", "claims")})
    states = {stage: row["status"] for stage, row in db.get_stage_statuses("src").items()}
    assert count == 2 and states == {"entities": "cancelled", "dates": "cancelled", "tables": "complete", "claims": "queued"}
    assert db.get_stage_statuses("src")["entities"]["error_text"] == "Interrupted"
    assert db.interrupt_unfinished_stages("0000", "Interrupted") == 0        # rows newer than the cutoff stay
