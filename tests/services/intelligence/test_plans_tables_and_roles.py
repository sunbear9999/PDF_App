"""Phase 3: processing plans, data-file tables, model validation, role quality."""
import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.data_dock_models import DataGridState
from core.models.producer_contract import ProducerBlocked, ProducerContext
from core.models.model_dependency_models import ModelDependencySpec
from core.registries.intelligence_stage_registry import (
    IntelligenceStageRegistry, builtin_stage_specs,
)
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.model_dependency_service import _check_labels
from core.services.intelligence.nli_relation_scorer import NliRelationScorer
from core.services.intelligence.processing_plan_service import ProcessingPlanService
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from core.services.intelligence.producers.tables_producer import TablesProducer
from core.services.intelligence.sentence_classifier_service import SentenceClassifierService
from core.services.intelligence.zero_shot_role_enhancer import ZeroShotRoleEnhancer

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "intelligence" / "sentence_roles_v1.json"
ENHANCER_DIR = os.environ.get(
    "PAPYRUS_TEST_ROLE_ENHANCER_DIR",
    os.path.join(os.path.expanduser("~"), ".local", "share", "Papyrus", "models",
                 "sentence_role_enhancer"),
)


def _plans():
    registry = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        registry.register(spec)
    return ProcessingPlanService(ProcessingPolicyService(stage_registry=registry), registry)


# ------------------------------------------------------------------ plans

def test_plan_explains_selection_prerequisites_and_unsupported_stages():
    plan = _plans().preview({"preset": "minimal", "stage_overrides": {"claims": True}},
                            "document")
    reasons = {item.stage: item.reason for item in plan.items if item.selected}
    assert reasons["claims"] == "your override"
    assert reasons["parsed_blocks"] == "preset"
    transcript = next(item for item in plan.items if item.stage == "transcript")
    assert transcript.status == "unsupported"


def test_audio_plan_pulls_transcript_as_a_prerequisite():
    plan = _plans().preview({"preset": "balanced"}, "audio")
    reasons = {item.stage: item.reason for item in plan.items if item.selected}
    assert reasons["transcript"] == "required by Entities, Embeddings"


def test_data_sources_get_a_table_index_plan():
    plan = _plans().preview({"preset": "balanced"}, "data")
    assert set(plan.runnable) == {"source_registered", "tables", "full_text_index", "embeddings"}
    assert "entities" not in plan.runnable


# ------------------------------------------------------------- data tables

class _Pm:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()

    def list_sources(self, include_removed=False):
        return [{"id": "d1", "path": "/data/x.csv", "source_type": "csv"}]


def test_csv_rows_become_searchable_row_artifacts():
    pm = _Pm()
    grid = DataGridState(dataset_id="x", name="x.csv", headers=["City", "Votes"],
                         rows=[["Austin", "41"], ["Boise", ""]])
    loader = SimpleNamespace(callback=lambda _path: grid, is_available=lambda: True,
                             unavailable_reason="")
    producer = TablesProducer(
        None, ArtifactService(project_manager=pm),
        SimpleNamespace(get=lambda _t: SimpleNamespace(data_loader_id="csv")),
        SimpleNamespace(get_data_source_loader=lambda _id: loader),
    )
    context = ProducerContext(source=pm.list_sources()[0], source_id="d1",
                              stage="tables", category="data")
    result = producer.run(context)
    rows = pm.db_intelligence.list_artifacts(source_id="d1", artifact_type="table_row")
    assert len(result.output_ids) == 3
    assert {row["exact_text"] for row in rows} == {"City: Austin; Votes: 41", "City: Boise"}
    assert {row["locator"]["row_index"] for row in rows} == {0, 1}


def test_csv_without_loader_is_blocked():
    producer = TablesProducer(None, SimpleNamespace(db=None), None, None)
    context = ProducerContext(source={"source_type": "csv"}, source_id="d1",
                              stage="tables", category="data")
    with pytest.raises(ProducerBlocked):
        producer.run(context)


# ------------------------------------------------------------ model checks

def test_task_model_must_declare_required_labels(tmp_path):
    spec = ModelDependencySpec(id="m", label="m", description="", kind="onnx_hf",
                               dest_dir=str(tmp_path), required_labels=["entailment"])
    (tmp_path / "config.json").write_text(json.dumps({"id2label": {"0": "positive", "1": "negative"}}))
    ok, error = _check_labels(spec, 2)
    assert not ok and "entailment" in error
    (tmp_path / "config.json").write_text(json.dumps(
        {"id2label": {"0": "contradiction", "1": "entailment", "2": "neutral"}}))
    assert _check_labels(spec, 3) == (True, "")
    assert not _check_labels(spec, 2)[0]  # output width must match the label map


# ------------------------------------------------------------- role quality

def _accuracy(classifier):
    data = json.loads(FIXTURE.read_text())
    texts = [item["text"] for item in data["items"]]
    results = classifier.classify(texts)
    correct = sum(r["label"] == item["role"] for r, item in zip(results, data["items"]))
    unknown = sum(r["label"] == "unknown" for r in results)
    return correct / len(texts), unknown


def test_heuristic_role_accuracy_does_not_regress():
    accuracy, _unknown = _accuracy(SentenceClassifierService(model_dir="/nonexistent"))
    assert accuracy >= 0.90  # Development regression, not generalization accuracy.


@pytest.mark.skipif(not os.path.isfile(os.path.join(ENHANCER_DIR, "model.onnx")),
                    reason="sentence-role enhancer model not installed")
def test_installed_enhancer_preserves_accuracy_and_can_abstain():
    scorer = NliRelationScorer(ENHANCER_DIR)
    enhanced = SentenceClassifierService(
        model_dir="/nonexistent", enhancer=ZeroShotRoleEnhancer(scorer, ENHANCER_DIR))
    accuracy, unknown = _accuracy(enhanced)
    assert unknown > 0 and accuracy >= 0.90
