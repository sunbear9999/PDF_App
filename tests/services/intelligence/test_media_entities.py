"""Audio and video sources get entities from their transcript, shared with document entities."""
import sqlite3
from types import SimpleNamespace

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord, EntityMention
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry, builtin_stage_specs
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline
from core.services.intelligence.processing_policy_service import ProcessingPolicyService


def _policy(settings=None):
    stages = IntelligenceStageRegistry()
    for spec in builtin_stage_specs():
        stages.register(spec)
    policy = ProcessingPolicyService(stage_registry=stages)
    policy.get_project_settings = lambda: dict(settings or {})
    return policy


def test_balanced_plan_for_audio_and_video_runs_entities_on_the_transcript():
    for category in ("audio", "video"):
        for transcribe in (True, False):            # also when the user transcribes by hand later
            plan = _policy().stages_for_preset("balanced", category, transcribe=transcribe)
            assert {"transcript", "entities", "entity_linking"} <= set(plan), (category, transcribe)
            assert plan.index("transcript") < plan.index("entities") < plan.index("entity_linking")
            assert "abbreviations" not in plan and "parsed_blocks" not in plan
    assert "entities" not in _policy({"auto_extract_entities": False}).stages_for_preset("balanced", "video")
    assert "entities" not in _policy().stages_for_preset("minimal", "video")


def test_a_name_spoken_in_a_transcript_joins_the_document_entity():
    connection = sqlite3.connect(":memory:")
    pm = SimpleNamespace(_conn=connection)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)

    class Extractor:
        id = "fixture"

        def extract(self, text, context):
            start = text.find("Renée Vidal")
            return [EntityMention("Renée Vidal", "PERSON", char_start=start, char_end=start + 11,
                                  normalized_key="renee vidal", extractor_id=self.id)] if start >= 0 else []
    pipeline = EntityExtractionPipeline(pm, service, SimpleNamespace(all=lambda: [Extractor()]))
    try:
        service.db.upsert_artifact(ArtifactRecord(artifact_id="sentence:doc", source_id="doc", artifact_type="sentence",
                                                  exact_text="Renée Vidal described the collection.", storage_ref_id="doc"))
        service.db.upsert_artifact(ArtifactRecord(
            artifact_id="segment:talk:0", source_id="talk", artifact_type="transcript_segment", storage_ref_id="talk:0",
            exact_text="Today Renée Vidal joins us to talk about it.", locator={"start": 1.5, "end": 4.0, "segment_index": 0}))
        pipeline.run({"id": "doc", "source_type": "pdf"})
        pipeline.run({"id": "talk", "source_type": "audio"})
        spoken = service.db.list_artifacts(source_id="talk", artifact_type="entity_mention", limit=10)
        assert [m["exact_text"] for m in spoken] == ["Renée Vidal"]
        canonical = service.db.get_artifact(spoken[0]["parent_artifact_id"])
        assert canonical["metadata"]["source_ids"] == ["doc", "talk"] and canonical["metadata"]["mention_count"] == 2
    finally:
        connection.close()
