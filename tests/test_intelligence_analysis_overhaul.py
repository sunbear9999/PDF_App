from types import SimpleNamespace
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import (
    DeterministicGraphAnalysisService,
)
from core.services.intelligence.sentence_classifier_service import (
    SentenceClassifierService,
)
from core.services.extraction.sentence_segmentation_service import (
    SentenceSegmentationService,
)
from tests.test_universal_intelligence_system import PM


def test_pdf_line_wraps_are_reconstructed_and_cross_block_fragments_merge():
    blocks = [
        SimpleNamespace(
            block_id="b1", block_type="paragraph", page_num=0,
            section_path=["Results"],
            exact_text="Neuroinflammation can produce mood abnormali\u00ad\n",
        ),
        SimpleNamespace(
            block_id="b2", block_type="paragraph", page_num=0,
            section_path=["Results"],
            exact_text="ties and cognitive difficulties in vulnerable patients.",
        ),
    ]
    sentences = SentenceSegmentationService().segment(blocks, "paper")
    assert len(sentences) == 1
    assert sentences[0]["text"] == (
        "Neuroinflammation can produce mood abnormalities and cognitive "
        "difficulties in vulnerable patients."
    )
    assert sentences[0]["is_fragment"] is False
    assert [span["block_id"] for span in sentences[0]["source_spans"]] == [
        "b1", "b2",
    ]


def test_artifact_upserts_and_scoped_revisions_are_semantically_idempotent():
    pm = PM()
    record = ArtifactRecord(
        artifact_id="argument-unit:idempotent", source_id="s1",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="sentence:one", exact_text="A grounded claim.",
        metadata={"argument_role": "claim"},
    )
    pm.db_intelligence.upsert_artifact(record)
    first = pm.db_intelligence.get_artifact(record.artifact_id)
    first_signature = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    )
    first_revision = pm.db_intelligence._conn.execute(
        "SELECT revision FROM intelligence_knowledge_revisions "
        "WHERE source_id='s1' AND family='argument'"
    ).fetchone()[0]
    pm.db_intelligence.upsert_artifact(record)
    second = pm.db_intelligence.get_artifact(record.artifact_id)
    second_revision = pm.db_intelligence._conn.execute(
        "SELECT revision FROM intelligence_knowledge_revisions "
        "WHERE source_id='s1' AND family='argument'"
    ).fetchone()[0]
    assert second["updated_at"] == first["updated_at"]
    assert second["payload_hash"] == first["payload_hash"]
    assert second_revision == first_revision
    assert pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    ) == first_signature


def test_superseding_removed_source_units_is_idempotent():
    pm = PM()
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="sentence:removed", source_id="s1",
        artifact_type="sentence", storage_ref_type="sentences",
        storage_ref_id="removed", exact_text="A stale split sentence fragment.",
    ))
    before = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["structure"]
    )
    assert pm.db_intelligence.mark_artifact_ids_status(
        ["sentence:removed"], "superseded"
    ) == 1
    after = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["structure"]
    )
    assert after != before
    assert pm.db_intelligence.get_artifact("sentence:removed")["status"] == "superseded"
    assert pm.db_intelligence.mark_artifact_ids_status(
        ["sentence:removed"], "superseded"
    ) == 0
    assert pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["structure"]
    ) == after
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="sentence:removed", source_id="s1",
        artifact_type="sentence", storage_ref_type="sentences",
        storage_ref_id="removed", exact_text="A stale split sentence fragment.",
    ))
    assert pm.db_intelligence.get_artifact("sentence:removed")["status"] == "complete"


def test_unrelated_source_changes_do_not_invalidate_scoped_signature():
    pm = PM()
    pm._sources.append({
        "id": "s2", "path": "/project/other.pdf",
        "source_type": "pdf", "title": "Other",
    })
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="argument-unit:s1", source_id="s1",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="s1", exact_text="Source one claim.",
        metadata={"argument_role": "claim"},
    ))
    signature = pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    )
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="argument-unit:s2", source_id="s2",
        artifact_type="argument_unit", storage_ref_type="source_span",
        storage_ref_id="s2", exact_text="Unrelated source claim.",
        metadata={"argument_role": "claim"},
    ))
    assert pm.db_intelligence.knowledge_signature(
        source_ids=["s1"], artifact_families=["argument"]
    ) == signature


def test_classifier_distinguishes_roles_and_keeps_ambiguous_prose_unknown():
    classifier = SentenceClassifierService(model_dir="/definitely/missing")
    results = classifier.classify(
        [
            "We propose a framework that should improve contextual evaluation.",
            "Because local comparisons expose divergence, the score explains bias.",
            "The experiment measured 84.2 percent accuracy on 500 samples.",
            "However, the method cannot represent every local context.",
            "The document contains several paragraphs about the topic.",
        ],
        contexts=[
            {"section_path": ["Introduction"]},
            {"section_path": ["Discussion"]},
            {"section_path": ["Results"]},
            {"section_path": ["Limitations"]},
            {"section_path": ["Background"]},
        ],
    )
    assert [item["label"] for item in results] == [
        "claim", "reasoning", "evidence", "limitation", "unknown",
    ]
    assert all(set(item["scores"]) >= {
        "claim", "reasoning", "evidence", "unknown"
    } for item in results)
