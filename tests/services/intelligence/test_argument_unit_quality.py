"""Argument extraction quality, eligibility, review retention and model failure."""
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.models.producer_contract import ProducerContext
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.producers.claims_producer import ClaimsProducer
from core.services.intelligence.sentence_classifier_service import SentenceClassifierService
from core.services.intelligence.zero_shot_role_enhancer import ZeroShotRoleEnhancer, _choice

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/intelligence/pdf_argument_roles_v1.json"


def _classifier():
    return SentenceClassifierService(model_dir="/nonexistent")


@pytest.mark.parametrize("text,role", [
    ("We conducted interviews with 45 respondents over six months.", "methodology"),
    ("In 2018 the office opened in this location.", "unknown"),
    ("The election used ranked-choice voting (Smith, 2020).", "unknown"),
    ("Critics contend that the policy confuses voters.", "counterclaim"),
    ("However, the office remained open throughout the summer.", "unknown"),
    ("The statute cannot override the constitutional guarantee.", "unknown"),
    ("The survey measured 82 percent agreement among respondents.", "evidence"),
    ("Because prices rose faster than wages, households lost purchasing power.", "reasoning"),
    ("The policy should be repealed because it imposes excessive costs.", "claim"),
    ("This claim arises from a request for judicial review.", "unknown"),
    ("The study was not tested on poor quality scanned documents.", "limitation"),
])
def test_role_cues_distinguish_actions_from_topic_words(text, role):
    result = _classifier().classify([text])[0]
    assert result["label"] == role
    assert result["argument_eligible"] == (role != "unknown")


@pytest.mark.parametrize("text,role", [
    ("We disagree.", "claim"),
    ("I concur.", "claim"),
    ("We disagree with the interpretation of these results.", "counterclaim"),
    ("The comparison is informative, demonstrating that the estimates are unstable.", "claim"),
    ("The analyst suggested that this account was incomplete.", "claim"),
    ("The committee indicated that the classification was incorrect.", "claim"),
    ("The opening section is about demonstrating the procedure.", "unknown"),
    ("We agreed to meet at noon.", "unknown"),
    ('The label reads "We disagree."', "unknown"),
])
def test_complete_stances_and_inflected_propositions(text, role):
    result = _classifier().classify([text], contexts=[{"is_fragment": len(text.split()) < 4}])[0]
    assert result["label"] == role


@pytest.mark.parametrize("text,role", [
    ("This conclusion cannot be squared with the governing framework.", "claim"),
    ("In other words, the two primary units were residency based.", "claim"),
    ("The State nevertheless contends that the right expired at statehood.", "counterclaim"),
    ("For instance, game appears to have persisted for several decades.", "evidence"),
    ("There are reports that members regularly hunted along the river.", "evidence"),
    ("I use the word household instead of family because it appears in the record.", "methodology"),
    ("In doing so, I made an assumption that these symbols were shared.", "limitation"),
])
def test_interpretive_attributed_and_reflexive_discourse_acts(text, role):
    result = _classifier().classify([text])[0]
    assert result["label"] == role
    assert result["argument_eligible"] is True


def test_narrative_report_predicate_survives_eligibility_but_reference_fragment_does_not():
    from core.models.extraction_patterns import NARRATIVE_ROLES
    context = {"structure": {"genre": "humanities", "argument_cues": {
        role: [pattern] for role, pattern in NARRATIVE_ROLES.items()}}}
    results = _classifier().classify([
        "The appointment appears in the register as a transfer.",
        "According to the archive, Volume 2, page 15.",
    ], contexts=[context, context])
    assert results[0]["label"] == "evidence"
    assert results[1]["label"] == "unknown"
    assert _classifier().classify(["We disagree."], contexts=[{"block_type": "heading"}])[0]["label"] == "unknown"


def _producer():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"), list_sources=lambda **_: [])
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    texts = ["We argue that the policy should be repealed.",
             "However, the office remained open throughout the summer.",
             "331 F.3d 1094, 1104 (9th Cir. 2003)."]
    for index, text in enumerate(texts):
        pm.db_intelligence.upsert_artifact(ArtifactRecord(
            artifact_id=f"s{index}", source_id="pdf", artifact_type="sentence",
            storage_ref_type="sentence", storage_ref_id=str(index), exact_text=text,
            locator={"page": 0, "block_id": f"pdf_p0_b{index}"},
        ))
    service = ArtifactService(project_manager=pm)
    producer = ClaimsProducer(pm, service, _classifier())
    context = ProducerContext(source={"id": "pdf"}, source_id="pdf", stage="claims", category="document")
    return pm.db_intelligence, producer, context


def test_background_is_retained_as_sentences_but_not_published_as_arguments():
    db, producer, context = _producer()
    result = producer.run(context)
    assert len(result.output_ids) == 1
    assert db.get_artifact(result.output_ids[0])["metadata"]["argument_role"] == "claim"
    assert len(db.list_artifacts(source_id="pdf", artifact_type="sentence")) == 3
    assert db.get_artifact("s1")["metadata"]["argument_eligible"] is False
    assert db.get_artifact("s1")["metadata"]["classifier_identity"]["producer_version"] == "5.3"
    first = db.get_artifact(result.output_ids[0])
    producer.run(context)
    assert db.get_artifact(first["artifact_id"])["updated_at"] == first["updated_at"]


def test_rerun_retires_old_noise_and_keeps_a_reviewed_argument():
    db, producer, context = _producer()
    for index in (1, 2):
        db.upsert_artifact(ArtifactRecord(
            artifact_id=ArtifactRecord.stable_id("pdf", "argument_unit", "source_span", f"s{index}"),
            source_id="pdf", artifact_type="argument_unit", storage_ref_type="source_span",
            storage_ref_id=f"s{index}", parent_artifact_id=f"s{index}",
            exact_text=db.get_artifact(f"s{index}")["exact_text"],
            metadata={"argument_role": "claim"},
        ))
    reviewed = ArtifactRecord.stable_id("pdf", "argument_unit", "source_span", "s1")
    noisy = ArtifactRecord.stable_id("pdf", "argument_unit", "source_span", "s2")
    db.save_artifact_revision(reviewed, review_state="verified")
    producer.run(context)
    assert db.get_artifact(noisy)["status"] == "superseded"
    assert db.get_artifact(reviewed)["status"] == "complete"
    assert db.get_artifact(reviewed)["metadata"]["argument_role"] == "claim"
    assert db.list_artifact_proposals(reviewed)


def test_zero_shot_neutral_hypotheses_abstain_instead_of_forcing_a_role():
    result = _choice(["claim", "evidence", "unknown"], [{"entailment": 0.1}] * 3)
    assert result["label"] == "unknown"
    assert result["abstention_reason"]


class _RestrictionScorer:
    def is_available(self):
        return True

    def score_pairs(self, pairs):
        return [{"entailment": 0.95 if "weakness or uncertainty" in hypothesis else 0.02}
                for _text, hypothesis in pairs]


def test_generic_nli_does_not_turn_a_legal_restriction_into_a_research_limitation():
    classifier = SentenceClassifierService(model_dir="/nonexistent",
        enhancer=ZeroShotRoleEnhancer(_RestrictionScorer(), "/nonexistent"))
    result = classifier.classify(["The defendant was sentenced to imprisonment for the offense."])[0]
    assert not result["argument_eligible"] and result["label"] == "unknown"
    assert result["suggested_role"] == "limitation"
    assert result["abstention_reason"] == "unsupported_role_cues"


def test_real_pdf_role_fixture_keeps_background_out_with_useful_recall():
    data = json.loads(FIXTURE.read_text())["items"]
    rows = [item for item in data if item["split"] == "validation_document"]
    results = _classifier().classify([row["text"] for row in rows], contexts=[row["context"] for row in rows])
    positive = sum(row["role"] != "unknown" for row in rows)
    tp = sum(row["role"] != "unknown" and result["argument_eligible"] for row, result in zip(rows, results))
    fp = sum(row["role"] == "unknown" and result["argument_eligible"] for row, result in zip(rows, results))
    assert fp == 0
    assert tp / positive >= 0.7


def test_custom_model_requires_explicit_supported_label_mapping(tmp_path):
    (tmp_path / "model.onnx").write_bytes(b"invalid")
    (tmp_path / "tokenizer.json").write_text("{}")
    (tmp_path / "labels.json").write_text('["LABEL_0", "LABEL_1"]')
    classifier = SentenceClassifierService(model_dir=str(tmp_path))
    result = classifier.classify(["We argue that the policy should be repealed."])[0]
    assert result["backend"] == "heuristic" and result["label"] == "claim"
    assert "supported sentence role" in classifier.status()["custom_model_error"]


def test_manual_model_setup_rejects_missing_invalid_and_duplicate_labels(tmp_path):
    from core.services.intelligence.model_dependency_service import ModelDependencyService, _check_labels
    service = ModelDependencyService(models_root=str(tmp_path))
    spec = service.get("sentence_classifier")
    path = Path(spec.dest_dir)
    path.mkdir()
    (path / "model.onnx").write_bytes(b"model")
    (path / "tokenizer.json").write_text("{}")
    assert service.status(spec.id) == "broken"
    for mapping in ('["LABEL_0"]', '["claim", "claim"]'):
        (path / "labels.json").write_text(mapping)
        assert not _check_labels(spec, 2)[0]
    (path / "labels.json").write_text('["claim", "unknown"]')
    assert _check_labels(spec, 2)[0]
    assert not _check_labels(spec, 3)[0]


def test_custom_identity_names_repository_revision_and_label_configuration(tmp_path):
    from core.services.intelligence.sentence_role_model import role_model_identity
    (tmp_path / "model.onnx").write_bytes(b"model")
    (tmp_path / "labels.json").write_text('["claim", "unknown"]')
    (tmp_path / ".papyrus-model.json").write_text('{"repository":"example/roles","revision":"revision123"}')
    identity = role_model_identity(tmp_path)
    assert identity["model_id"] == "example/roles"
    assert identity["model_version"] == "revision123"
    before = identity["configuration_digest"]
    (tmp_path / "labels.json").write_text('["evidence", "unknown"]')
    assert role_model_identity(tmp_path)["configuration_digest"] != before


def test_custom_classifier_abstains_on_ties_and_rejects_invalid_output():
    classifier = _classifier()
    classifier._onnx_labels = ["claim", "evidence", "unknown"]
    result = classifier._onnx_prediction("A substantive sentence.", [1.0, 1.0, 0.0])
    assert result["label"] == "unknown" and result["abstention_reason"]
    assert classifier._onnx_prediction("A substantive sentence.", [6.0, 0.0, 0.0])["label"] == "claim"
    with pytest.raises(ValueError):
        classifier._onnx_prediction("A substantive sentence.", [float("nan"), 0.0, 0.0])
    with pytest.raises(ValueError):
        classifier._onnx_prediction("A substantive sentence.", [1.0])


def test_reviewed_argument_with_changed_segmentation_is_retained_for_review():
    db, producer, context = _producer()
    db.upsert_artifact(ArtifactRecord(
        artifact_id="reviewed-old-span", source_id="pdf", artifact_type="argument_unit",
        parent_artifact_id="old-sentence", exact_text="A user-confirmed historical argument.",
        locator={"page": 0, "block_id": "pdf_p0_b9", "char_start": 5, "char_end": 40},
        metadata={"argument_role": "claim"},
    ))
    db.save_artifact_revision("reviewed-old-span", review_state="verified")
    producer.run(context)
    retained = db.get_artifact("reviewed-old-span")
    assert retained["status"] == "complete" and retained["review_state"] == "verified"
    assert retained["metadata"]["migration_conflict"]
    assert db.resolve_artifact_alias("reviewed-old-span")["status"] == "needs_review"
