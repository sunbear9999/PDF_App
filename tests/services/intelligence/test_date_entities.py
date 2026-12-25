import sqlite3
from types import SimpleNamespace

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.models.producer_models import deterministic
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.date_entities import date_entity_id, publish_date_entities
from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline


def _service():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"), list_sources=lambda **_: [],
                         get_metadata=lambda *_a, **_k: None)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    return pm, ArtifactService(pm)


def _date(service, source, identity, phrase, value, precision="year", role="event", start=10):
    service.db.upsert_artifact(ArtifactRecord(
        artifact_id=identity, source_id=source, artifact_type="date_mention", exact_text=f"In {phrase} the cah met.",
        normalized_text=value, locator={"block_id": f"{source}_p0_b1", "page": 0, "char_start": start,
                                        "char_end": start + len(phrase)},
        metadata={"exact_text": phrase, "normalized_date": value, "precision": precision, "context_role": role,
                  "timeline_eligible": role == "event"}))


def _publish(service, source):
    return publish_date_entities(service, {"id": source}, deterministic("date_extraction", "1.7"))


def test_one_project_wide_date_entity_per_value_and_precision():
    pm, service = _service()
    try:
        _date(service, "a", "d1", "1765", "1765")
        _date(service, "b", "d2", "1765", "1765")
        _date(service, "b", "d3", "1840’s", "1840", precision="decade", start=40)
        _date(service, "b", "d4", "1984", "1984", role="citation", start=60)
        _publish(service, "a"), _publish(service, "b")
        year = service.db.get_artifact(date_entity_id("1765"))
        assert year["metadata"]["entity_type"] == "DATE"
        assert (year["metadata"]["mention_count"], year["metadata"]["source_count"]) == (2, 2)
        assert service.db.get_artifact(date_entity_id("1840s"))["exact_text"] == "1840’s"
        assert service.db.get_artifact(date_entity_id("1984")) is None  # citation years are not dates of the world
        mention = service.db.list_entity_mentions_for_canonical(date_entity_id("1765"))[0]
        assert mention["locator"]["char_start"] == 10 and mention["metadata"]["coordinate_basis"] == "block"
    finally:
        pm._conn.close()


def test_rerun_is_idempotent_and_entities_stage_leaves_dates_alone():
    pm, service = _service()
    try:
        _date(service, "a", "d1", "1765", "1765")
        first = _publish(service, "a")
        assert _publish(service, "a") == first
        pipeline = EntityExtractionPipeline(artifact_service=service,
                                            extractor_registry=SimpleNamespace(all=lambda: []))
        pipeline.run({"id": "a"})
        rows = service.db.list_entity_mentions_for_canonical(date_entity_id("1765"))
        assert len(rows) == 1 and rows[0]["status"] == "complete"
    finally:
        pm._conn.close()
