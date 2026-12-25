"""Phase 3: executable producers, truthful outcomes and fingerprints.

Headless: in-memory IntelligenceDB, stub process registry, no models.
"""
import sqlite3
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord, StageSpec, StageStatus
from core.models.producer_contract import (
    ProducerBlocked, ProducerCancelled, ProducerContext, ProducerResult,
)
from core.models.producer_models import NO_MODEL, deterministic, identity_of
from core.plugins.papyrus_api import _PluginIntelligenceNamespace
from core.registries.intelligence_producer_registry import IntelligenceProducerRegistry
from core.registries.intelligence_stage_registry import (
    IntelligenceStageRegistry, builtin_stage_specs,
)
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.intelligence_scheduler import IntelligenceScheduler
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from core.services.intelligence.producers.claims_producer import ClaimsProducer
from core.services.intelligence.sentence_classifier_service import SentenceClassifierService
from core.services.intelligence.zero_shot_role_enhancer import ZeroShotRoleEnhancer


class _Project:
    def __init__(self, sources=None):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self.sources = sources or [{"id": "s1", "path": "/tmp/none.pdf", "source_type": "pdf"}]
        self.metadata = {}

    def list_sources(self, include_removed=False):
        return list(self.sources)

    def get_metadata(self, key, default=None):
        return self.metadata.get(key, default)

    def set_metadata(self, key, value):
        self.metadata[key] = value

    def get_video_transcript(self, _source_id):
        return {}


class _Registry:
    """ProcessRegistry stand-in: records jobs, never starts threads."""
    def __init__(self):
        self.jobs, self.cancelled, self.active_job = [], [], None

    def enqueue_runner(self, runner, name, job_type="Agent", is_express=False, metadata=None):
        job = SimpleNamespace(id=f"job{len(self.jobs)}", source_id=metadata["source_id"],
                              stage=metadata["stage"], runner=runner)
        runner.job = job
        self.jobs.append(job)
        return job

    def cancel_job(self, job_id):
        self.cancelled.append(job_id)

    def complete_job(self, job_id):
        pass

    def update_job_status(self, *_):
        pass


class _Producer:
    producer_id = "plugin_counter"

    def __init__(self, behaviour=None):
        self.calls = 0
        self.behaviour = behaviour

    def identity(self, context):
        return deterministic(self.producer_id, context.producer_version)

    def run(self, context):
        self.calls += 1
        if self.behaviour:
            self.behaviour(context)
        return ProducerResult(output_ids=["artifact:x"])


def _setup(producers=None, specs=None):
    pm = _Project()
    stage_registry = IntelligenceStageRegistry()
    for spec in specs or builtin_stage_specs():
        stage_registry.register(spec)
    artifacts = ArtifactService(project_manager=pm)
    policy = ProcessingPolicyService(project_manager=pm, stage_registry=stage_registry)
    scheduler = IntelligenceScheduler(
        process_registry=_Registry(), project_manager=pm, artifact_service=artifacts,
        policy_service=policy, stage_registry=stage_registry, producer_registry=producers,
    )
    if producers is None:
        stage_registry.bind_producers(scheduler.producer_registry)
    return pm, scheduler, stage_registry


def _complete(scheduler, stage):
    run = SimpleNamespace(source_id="s1", stage=stage, run_id=f"run:{stage}", job=None)
    result = scheduler.run_stage_now("s1", stage)
    scheduler._finalize(run, result)
    return result


# ------------------------------------------------------------ registration

def test_plugin_stage_registers_runs_and_unloads():
    pm, scheduler, stages = _setup()
    core = SimpleNamespace(intelligence_stage_registry=stages,
                           intelligence_producer_registry=scheduler.producer_registry)
    producer = _Producer()
    api = _PluginIntelligenceNamespace(core, "demo", [], [])
    api.register_stage(StageSpec(id="demo_stage", source_categories=["document"],
                                 dependencies=["source_registered"]), producer=producer)
    _complete(scheduler, "source_registered")
    result = _complete(scheduler, "demo_stage")
    assert result["status"] == "complete" and producer.calls == 1
    assert result["identity"]["producer_id"] == "plugin_counter"

    scheduler.enqueue_stage("s1", "demo_stage", force=True)
    assert scheduler.cancel_stage_jobs(stages.stages_owned_by("demo")) == 1
    scheduler.producer_registry.remove_by_plugin("demo")
    stages.remove_by_plugin("demo")
    assert stages.get("demo_stage") is None and not scheduler.producer_registry.has("demo_stage")


def test_stage_without_producer_or_with_cycle_is_rejected():
    _pm, scheduler, stages = _setup()
    with pytest.raises(ValueError, match="no registered producer"):
        stages.register(StageSpec(id="orphan", source_categories=["document"]))
    scheduler.producer_registry.register("a", _Producer())
    scheduler.producer_registry.register("b", _Producer())
    stages.register(StageSpec(id="a", dependencies=["b"], source_categories=["document"]))
    with pytest.raises(ValueError, match="cycle"):
        stages.register(StageSpec(id="b", dependencies=["a"], source_categories=["document"]))
    assert stages.get("b") is None  # rolled back


def test_duplicate_queue_requests_coalesce():
    _pm, scheduler, _ = _setup()
    first = scheduler.enqueue_stage("s1", "source_registered")
    second = scheduler.enqueue_stage("s1", "source_registered", force=True)
    assert first is second and len(scheduler.process_registry.jobs) == 1


# --------------------------------------------------------------- outcomes

def test_missing_transcript_is_blocked_not_failed_or_complete():
    pm, scheduler, _ = _setup()
    pm.sources = [{"id": "s1", "path": "/tmp/a.mp3", "source_type": "audio"}]
    _complete(scheduler, "source_registered")
    result = _complete(scheduler, "transcript")
    assert result["status"] == StageStatus.BLOCKED.value
    assert "transcription" in result["error"].lower()
    row = pm.db_intelligence.get_stage_statuses("s1")["transcript"]
    assert row["status"] == "blocked"


def test_unfinished_dependency_blocks_with_reason():
    _pm, scheduler, _ = _setup()
    result = scheduler.run_stage_now("s1", "sections")
    assert result["status"] == "blocked" and "parsed_blocks" in result["error"]


def test_cancellation_is_recorded_as_cancelled():
    producers = IntelligenceProducerRegistry()
    producers.register("source_registered", _Producer())
    producers.register("slow", _Producer(lambda ctx: ctx.raise_if_cancelled()))
    spec = StageSpec(id="slow", source_categories=["document"])
    _pm, scheduler, _ = _setup(producers, [*builtin_stage_specs()[:1], spec])
    result = scheduler.run_stage_now("s1", "slow", cancel_check=lambda: False)
    assert result["status"] == "complete"
    flag = {"stop": False}
    producers.register("slow", _Producer(lambda ctx: (flag.update(stop=True), ctx.raise_if_cancelled())))
    result = scheduler.run_stage_now("s1", "slow", cancel_check=lambda: flag["stop"])
    assert result["status"] == "cancelled"


def test_results_after_project_close_are_discarded():
    pm, scheduler, _ = _setup()
    scheduler.enqueue_stage("s1", "source_registered")
    worker = next(iter(scheduler._workers))
    scheduler.on_project_closing()
    assert scheduler.process_registry.cancelled  # queued work cancelled
    result = scheduler.run_stage_now("s1", "source_registered", worker=worker)
    assert result["status"] == "cancelled"
    scheduler._on_worker_done(worker, {"source_id": "s1", "stage": "source_registered",
                                       "status": "complete", "output_artifact_ids": ["x"]})
    status = pm.db_intelligence.get_stage_statuses("s1").get("source_registered") or {}
    assert status.get("status") != "complete"


# ------------------------------------------------------------ fingerprints

def test_unrelated_settings_do_not_invalidate_but_declared_ones_do():
    _pm, scheduler, _ = _setup()
    _complete(scheduler, "source_registered")
    assert scheduler.is_stage_current("s1", "source_registered")
    scheduler.policy_service.set_project_settings({"auto_extract_tables": False})
    assert scheduler.is_stage_current("s1", "source_registered")
    before = scheduler._stage_fingerprint("s1", "claims")["settings_hash"]
    scheduler.policy_service.set_project_settings({"use_sentence_role_enhancer": False})
    assert scheduler._stage_fingerprint("s1", "claims")["settings_hash"] != before


# ---------------------------------------------------------------- identity

def test_every_published_artifact_names_its_method():
    pm, scheduler, _ = _setup()
    _complete(scheduler, "source_registered")
    (row,) = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="source")
    assert row["model_name"] == NO_MODEL
    assert identity_of(row).method_kind == "deterministic"
    run = pm.db_intelligence.latest_stage_run("s1", "source_registered")
    assert pm.db_intelligence.stage_run_identities([run["run_id"]])[run["run_id"]][
        "producer_id"] == "source_registry"


class _FakeScorer:
    """Entailment logits that favour the 'evidence' hypothesis."""
    def is_installed(self):
        return True

    def is_available(self):
        return True

    def model_marker(self):
        return {"repository": "Xenova/nli-deberta-v3-xsmall", "revision": "2a4f614"}

    def score_pairs(self, pairs):
        return [{"entailment": 0.95 if "as evidence" in hypothesis else 0.02}
                for _text, hypothesis in pairs]


def _sentence_rows(pm):
    for index, text in enumerate(["The survey measured 40 percent participation in the spring season.",
                                  "We argue that the policy should be repealed."]):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=f"sent{index}", source_id="s1", artifact_type="sentence",
            storage_ref_type="t", storage_ref_id=str(index), exact_text=text,
            locator={"page": 0, "block_id": "b", "char_start": index},
        ))


def test_claims_record_heuristic_or_enhancer_identity_per_unit():
    pm, _scheduler, _ = _setup()
    _sentence_rows(pm)
    classifier = SentenceClassifierService(
        model_dir="/nonexistent", enhancer=ZeroShotRoleEnhancer(_FakeScorer(), "/nonexistent"))
    classifier._classify_heuristic = lambda text, ctx=None: {
        "label": "unknown" if "survey" in text else "claim", "confidence": 0.3,
        "scores": {}, "aux": [], "backend": "heuristic"}
    producer = ClaimsProducer(pm, ArtifactService(project_manager=pm), classifier)
    context = ProducerContext(source={"id": "s1"}, source_id="s1", stage="claims",
                              category="document")
    producer.run(context)
    units = {row["parent_artifact_id"]: row for row in pm.db_intelligence.list_artifacts(
        source_id="s1", artifact_type="argument_unit")}
    enhanced, heuristic = units["sent0"], units["sent1"]
    assert enhanced["metadata"]["argument_role"] == "evidence"
    assert enhanced["confidence"] <= 0.55
    assert identity_of(enhanced).backend == "zero_shot_nli"
    assert enhanced["model_name"] == "Xenova/nli-deberta-v3-xsmall"
    assert identity_of(heuristic).method_kind == "heuristic"
    assert heuristic["model_name"] == NO_MODEL
    assert producer.identity(context).backend == "heuristic+zero_shot_nli"


def test_identity_only_change_is_not_a_proposal_for_reviewed_rows():
    pm = _Project()
    db = pm.db_intelligence
    record = ArtifactRecord(artifact_id="a", source_id="s1", artifact_type="sentence",
                            storage_ref_type="t", storage_ref_id="a", exact_text="Same text")
    db.upsert_artifact(deterministic("v1").stamp(record))
    db.upsert_artifact(deterministic("v2").stamp(record))
    assert identity_of(db.get_artifact("a")).producer_id == "v2"  # refreshed in place
    db.save_artifact_revision("a", review_state="verified")
    db.upsert_artifact(deterministic("v3").stamp(record))
    assert db.list_artifact_proposals("a") == []  # identity-only: no spurious proposal
    assert identity_of(db.get_artifact("a")).producer_id == "v2"  # reviewed keeps origin
    db.upsert_artifact(deterministic("v3").stamp(ArtifactRecord(
        **{**record.__dict__, "exact_text": "Different text"})))
    assert db.get_artifact("a")["exact_text"] == "Same text"
    assert len(db.list_artifact_proposals("a")) == 1  # real change is still proposed


def test_classifier_status_says_heuristic_is_active_without_models():
    status = SentenceClassifierService(model_dir="/nonexistent").status()
    assert status["active"].startswith("Built-in heuristic")
    assert not status["custom_model_installed"] and not status["enhancer_installed"]


def test_waiting_for_transcription_is_visible_in_run_history():
    pm, scheduler, _ = _setup()
    pm.sources = [{"id": "s1", "path": "/tmp/a.mp3", "source_type": "audio"}]
    scheduler.enqueue_source("s1", ["source_registered", "transcript", "claims"])
    runs = {run["stage"]: run for run in pm.db_intelligence.list_stage_runs(source_id="s1")}
    assert runs["claims"]["status"] == "blocked"
    assert "transcription" in runs["claims"]["error_text"].lower()


def test_inline_stage_discarded_after_project_generation_changes():
    producers = IntelligenceProducerRegistry()
    producer = _Producer()
    producers.register("source_registered", producer)
    pm, scheduler, _ = _setup(producers, builtin_stage_specs()[:1])
    producer.behaviour = lambda _: scheduler.on_project_closing()
    result = scheduler.run_stage_inline("s1", "source_registered")
    assert result["status"] == "cancelled"
    assert pm.db_intelligence.get_stage_statuses("s1").get("source_registered", {}).get("status") != "complete"


def test_successful_empty_claims_stage_stays_current():
    producers = IntelligenceProducerRegistry()
    producer = _Producer()
    producer.run = lambda _: ProducerResult(output_ids=[])
    producers.register("claims", producer)
    pm, scheduler, _ = _setup(producers, [StageSpec("claims", source_categories=["document"])])
    scheduler._assert_dependencies_complete = lambda *_: None
    result = scheduler.run_stage_inline("s1", "claims")
    assert result["status"] == "complete" and not result["output_artifact_ids"]
    assert scheduler.is_stage_current("s1", "claims")
    run = pm.db_intelligence.latest_stage_run("s1", "claims")
    assert run["status"] == "complete"
