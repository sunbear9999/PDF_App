"""Save a selected name as an entity; look a selection up as an entity."""
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord, EntityMention
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entities.user_names import UserNameExtractor, name_problem
from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline
from core.services.intelligence.user_entity_service import UserEntityService


def _rule(surface, kind="WORK", rule_id="r1"):
    return {"rule_id": rule_id, "entity_type": kind, "key": surface.casefold(), "metadata": {"surface": surface}}


def test_extractor_finds_the_name_as_written_in_capitals_and_at_a_sentence_start_only():
    found = UserNameExtractor([_rule("Testaments of Ixil")]).extract(
        "Testaments of Ixil, TESTAMENTS OF IXIL and testaments of Ixil; the testaments of ixil differ; "
        "Testaments of\nIxil wraps.")
    assert [m.surface_text for m in found] == ["Testaments of Ixil", "TESTAMENTS OF IXIL", "testaments of Ixil",
                                               "Testaments of\nIxil"]
    assert all(m.metadata["authoritative"] and m.entity_type == "WORK" for m in found)


def test_longer_declared_names_win_and_names_are_whole_words():
    found = UserNameExtractor([_rule("Crow", "NORP", "a"), _rule("Crow Tribe", "ORG", "b")]).extract(
        "The Crow Tribe met. Crowley left. A Crow spoke.")
    assert [(m.surface_text, m.entity_type) for m in found] == [("Crow Tribe", "ORG"), ("Crow", "NORP")]


def test_values_and_passages_cannot_be_declared():
    assert name_problem("1868", "DATE") and name_problem("x", "PERSON") and name_problem("a " * 200, "PERSON")
    assert name_problem("Crow Tribe", "ORG") == ""


@pytest.fixture
def project():
    connection = sqlite3.connect(":memory:")
    pm = SimpleNamespace(_conn=connection, db_lock=threading.RLock(), get_metadata=lambda *_a, **_k: None,
                         get_source_record_by_path=lambda path: {"id": path})
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)

    class Extractor:          # the automatic layer: tags only "Ixil" as a place
        id = "fixture"

        def extract(self, text, context):
            start = text.find("Ixil")
            return [EntityMention("Ixil", "LOCATION", char_start=start, char_end=start + 4,
                                  normalized_key="ixil", extractor_id=self.id)] if start >= 0 else []
    pipeline = EntityExtractionPipeline(pm, service, SimpleNamespace(all=lambda: [Extractor()]))
    scheduler = SimpleNamespace(calls=[], enqueue_source=lambda source_id, **kw: scheduler.calls.append((source_id, kw)) or [1])
    yield pm, service, pipeline, UserEntityService(pm, scheduler), scheduler
    connection.close()


def _sentence(service, source, text):
    service.db.upsert_artifact(ArtifactRecord(artifact_id="sentence:" + source, source_id=source, artifact_type="sentence",
                                              exact_text=text, storage_ref_id=source))


def _mentions(service, source):
    return [(r["exact_text"], r["metadata"]["entity_type"]) for r in
            service.db.list_artifacts(source_id=source, artifact_type="entity_mention", status="complete", limit=50)]


def test_declaring_a_name_reprocesses_its_sources_and_the_entities_stage_applies_it(project):
    pm, service, pipeline, users, scheduler = project
    _sentence(service, "a", "The Testaments of Ixil were copied twice.")
    _sentence(service, "b", "Nothing relevant here.")
    pipeline.run({"id": "a"})
    assert _mentions(service, "a") == [("Ixil", "LOCATION")]
    before = pipeline.configuration_identity({}, "a")

    result = users.declare_entity("Testaments of Ixil", "WORK", path="a")
    assert result["sources"] == 1 and [call[0] for call in scheduler.calls] == ["a"]
    assert pipeline.configuration_identity({}, "a") != before          # "a" is stale ...
    assert pipeline.configuration_identity({}, "b") == pipeline.configuration_identity({}, "")   # ... "b" is not
    pipeline.run({"id": "a"})
    assert _mentions(service, "a") == [("Testaments of Ixil", "WORK")]   # the automatic "Ixil" gave way

    looked = users.lookup_selection("  Testaments of Ixil, ", path="a")
    assert looked["declared"]["entity_type"] == "WORK"
    assert [(e["name"], e["entity_type"], e["mentions"]) for e in looked["entities"]] == [("Testaments of Ixil", "WORK", 1)]


def test_forgetting_a_name_undoes_it_with_forced_reruns(project):
    pm, service, pipeline, users, scheduler = project
    _sentence(service, "a", "The Testaments of Ixil were copied twice.")
    rule = users.declare_entity("Testaments of Ixil", "WORK", path="a")["rule_id"]
    users.declare_entity("Testaments of Ixil", "EVENT", path="a")          # a new type replaces the decision
    assert [r["entity_type"] for r in pm.db_intelligence.user_entity_names()] == ["EVENT"]
    rule = pm.db_intelligence.user_entity_names()[0]["rule_id"]
    scheduler.calls.clear()
    result = users.forget_entity(rule)
    assert result["removed"] == 1 and scheduler.calls[0][1]["force_stages"]
    pipeline.run({"id": "a"})
    assert _mentions(service, "a") == [("Ixil", "LOCATION")]
    with pytest.raises(ValueError):
        users.forget_entity(rule)


def test_lookup_of_an_unknown_name_offers_to_save_it(project):
    _pm, service, _pipeline, users, _scheduler = project
    looked = users.lookup_selection("Crow Tribe", path="a")
    assert looked["entities"] == [] and looked["declared"] is None and looked["problem"] == ""
    assert any(t["id"] == "ORG" for t in looked["types"]) and not any(t["id"] == "DATE" for t in looked["types"])
    with pytest.raises(ValueError):
        users.declare_entity("Crow Tribe", "MONEY")
