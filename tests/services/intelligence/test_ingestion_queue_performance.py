from types import SimpleNamespace

from core.engine.process_manager import ProcessRegistry
from core.models.intelligence_models import ArtifactRecord
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry, builtin_stage_specs
from core.services.intelligence.intelligence_scheduler import IntelligenceScheduler, PROJECT_STAGE_PRIORITY
from core.services.intelligence.processing_policy_service import (
    ENRICHMENT_PRIORITY, REQUESTED_STAGE_PRIORITY, SEARCH_READY_PRIORITY,
)
from core.services.intelligence.stage_fingerprint import _dependency_hash, _dependency_outputs, matches_older_form
from tools.extraction_eval.pipeline_run import _memory_project


def _registry():
    registry = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        registry.register(spec)
    return registry


def test_batch_priorities_keep_data_and_document_discovery_dependencies(monkeypatch):
    scheduler = IntelligenceScheduler(stage_registry=_registry())
    records = {}
    monkeypatch.setattr(scheduler, "enqueue_stage",
                        lambda source, stage, **kw: records.setdefault((source, stage), kw["priority"]))
    for category in ("document", "data"):
        monkeypatch.setattr(scheduler, "_source_by_id", lambda _, kind=category: {"id": kind})
        monkeypatch.setattr(scheduler, "_category_for_source", lambda _, kind=category: kind)
        stages = ["full_text_index", "claims"] if category == "document" else ["full_text_index"]
        scheduler.enqueue_source(category, stages)
    assert records["document", "sections"] == records["document", "full_text_index"] == SEARCH_READY_PRIORITY
    assert records["document", "claims"] == ENRICHMENT_PRIORITY
    assert records["data", "tables"] == records["data", "full_text_index"] == SEARCH_READY_PRIORITY


def test_requests_promote_only_queued_job_and_preserve_project_barrier(monkeypatch):
    processes = ProcessRegistry()
    processes.active_job = SimpleNamespace(id="already-running")
    scheduler = IntelligenceScheduler(stage_registry=_registry(), process_registry=processes)
    pending = [SimpleNamespace(id="enrichment", priority=ENRICHMENT_PRIORITY),
               SimpleNamespace(id="requested", priority=ENRICHMENT_PRIORITY),
               SimpleNamespace(id="project", priority=PROJECT_STAGE_PRIORITY)]
    processes.pending_queue[:] = pending
    scheduler._jobs_by_key.update({("s", "claims"): pending[1], ("s", "entity_linking"): pending[2]})
    monkeypatch.setattr(scheduler, "_promote_job", lambda job, priority: processes.promote_pending(job.id, priority))
    scheduler.enqueue_stage("s", "claims", priority=REQUESTED_STAGE_PRIORITY, force=True)
    scheduler.enqueue_stage("s", "entity_linking", priority=REQUESTED_STAGE_PRIORITY)
    assert [item.id for item in processes.pending_queue] == ["requested", "enrichment", "project"]
    assert processes.active_job.id == "already-running"


def test_dependency_fingerprint_includes_metadata_and_artifact_aliases(monkeypatch):
    pm = _memory_project()
    db = pm.db_intelligence
    parent = "sentence"
    db.upsert_artifact(ArtifactRecord(artifact_id=parent, source_id="s", artifact_type="sentence",
                                      exact_text="Source passage", metadata={"block_type": "paragraph"}))
    assert db.get_artifact(parent)["revision"] == 1
    monkeypatch.setattr(db, "latest_stage_run", lambda *_: {"output_artifact_ids": [parent]})
    scheduler = SimpleNamespace(project_manager=pm, stage_registry=_registry(),
                                _category_for_source=lambda _: "document")
    snapshot = lambda: _dependency_outputs(scheduler, {"id": "s"}, "claims")
    first = snapshot()
    db.update_artifact_metadata(parent, {"class_label": "claim", "classifier_version": "example"})
    assert first == snapshot()  # Machine annotation is an output, not the source text input.
    assert db.artifact_fingerprint_rows([parent]) != db.artifact_fingerprint_rows([parent], base_prose=True)
    db.update_artifact_metadata(parent, {"block_type": "caption"})
    assert db.get_artifact(parent)["revision"] == 1
    second = snapshot()
    assert first != second
    db.record_artifact_alias(parent, None, "needs_review", "ambiguous")
    assert second != snapshot()


def test_reviewed_role_remains_part_of_prose_fingerprint():
    pm = _memory_project()
    db = pm.db_intelligence
    db.upsert_artifact(ArtifactRecord(artifact_id="s", source_id="source", artifact_type="sentence",
                                      exact_text="Reviewed passage", metadata={"class_label": "claim"}))
    db.save_artifact_revision("s", review_state="verified")
    before = db.artifact_fingerprint_rows(["s"], base_prose=True)
    db.update_artifact_metadata("s", {"class_label": "reasoning"})
    assert db.artifact_fingerprint_rows(["s"], base_prose=True) != before


def test_moving_a_file_does_not_make_its_results_out_of_date():
    pm = _memory_project()
    db = pm.db_intelligence
    db.upsert_artifact(ArtifactRecord(artifact_id="s", source_id="source", source_path="/old/lake.pdf",
                                      artifact_type="sentence", exact_text="Source passage"))
    recorded = "output of the run"
    db.latest_stage_run = lambda *_: {"output_artifact_ids": ["s"], "input_hash": recorded}
    scheduler = SimpleNamespace(project_manager=pm, stage_registry=_registry(),
                                _category_for_source=lambda _: "document")
    source, spec = {"id": "source"}, scheduler.stage_registry.get("dates")
    now = _dependency_hash(scheduler, source, "dates", spec)
    older = _dependency_hash(scheduler, source, "dates", spec, with_location=True)
    # A project processed before the path left the hash is not processed again.
    assert now != older and matches_older_form(scheduler, source, "dates", older)
    db._conn.execute("UPDATE intelligence_artifacts SET source_path='/new/lake.pdf'")
    assert _dependency_hash(scheduler, source, "dates", spec) == now
    assert not matches_older_form(scheduler, source, "dates", older)
    db._conn.execute("UPDATE intelligence_artifacts SET exact_text='Changed passage'")
    assert _dependency_hash(scheduler, source, "dates", spec) != now
