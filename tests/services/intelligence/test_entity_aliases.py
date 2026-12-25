"""Aliases on entities, starred concepts becoming entities, word matching and legacy vectors."""
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.embedding_identity import (
    VECTOR_CURRENT, VECTOR_LEGACY, VECTOR_STALE, embedding_input_hash, vector_state)
from core.services.intelligence.entities.user_names import UserNameExtractor, digest
from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline
from core.services.intelligence.reading_list.term_matching import word_pattern
from core.services.intelligence.research_focus_service import ResearchFocusService
from core.services.intelligence.user_entity_service import UserEntityService

NOMIC = "nomic-embed-text:latest"


def _rule(surface, kind="CONCEPT", rule_id="r1", **meta):
    return {"rule_id": rule_id, "entity_type": kind, "key": surface.casefold(), "metadata": {"surface": surface, **meta}}


def test_aliases_are_mentions_of_the_same_entity_and_concepts_take_plurals():
    found = UserNameExtractor([_rule("disease", aliases=["sickness"], target_key="disease")]).extract(
        "Diseases spread; the sickness returned. Diseased cattle and sicknesses too. Diseasement is not a word.")
    assert sorted(m.surface_text for m in found) == ["Diseases", "sickness", "sicknesses"]
    assert {m.normalized_key for m in found} == {"disease"}
    assert {m.metadata["reason"].get("alias") for m in found} == {None, "sickness"}


def test_people_do_not_take_plural_endings_and_extras_change_the_digest():
    assert UserNameExtractor([_rule("Landa", "PERSON")]).extract("Landas and Landa.")[0].surface_text == "Landa"
    plain = digest([_rule("Landa", "PERSON")])
    assert digest([_rule("Landa", "PERSON")]) == plain
    assert digest([_rule("Landa", "PERSON", aliases=["Diego de Landa"])]) != plain


@pytest.fixture
def project():
    connection = sqlite3.connect(":memory:")
    pm = SimpleNamespace(_conn=connection, db_lock=threading.RLock(), get_metadata=lambda *_a, **_k: None,
                         get_source_record_by_path=lambda path: {"id": path}, bus=None)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    pipeline = EntityExtractionPipeline(pm, service, SimpleNamespace(all=lambda: []))
    scheduler = SimpleNamespace(calls=[], enqueue_source=lambda source_id, **kw: scheduler.calls.append((source_id, kw)) or [1])
    users = UserEntityService(pm, scheduler)
    yield pm, service, pipeline, users, scheduler
    connection.close()


def _sentence(service, source, text, n=0):
    service.db.upsert_artifact(ArtifactRecord(artifact_id=f"sentence:{source}:{n}", source_id=source,
                                              artifact_type="sentence", exact_text=text, storage_ref_id=f"{source}:{n}"))


def _mentions(service, source):
    rows = service.db.list_artifacts(source_id=source, artifact_type="entity_mention", status="complete", limit=50)
    return sorted((r["exact_text"], r.get("parent_artifact_id")) for r in rows)


def test_a_starred_concept_becomes_an_entity_and_its_aliases_join_it(project):
    pm, service, pipeline, users, scheduler = project
    _sentence(service, "a", "Disease reached the coast.", 0)
    _sentence(service, "a", "The sickness spread inland.", 1)
    focuses = ResearchFocusService(pm, users)

    starred = focuses.set_concept_focus("disease")
    assert starred["declared"] and starred["sources"] == 1 and scheduler.calls[-1][0] == "a"
    assert focuses.list_focuses()[0]["kind"] == "concept"          # not processed yet
    pipeline.run({"id": "a"})
    focus = focuses.list_focuses()[0]
    assert focus["kind"] == "entity" and focus["entity_type"] == "CONCEPT" and not focus["missing"]
    entity_id = focus["entity_id"]

    result = users.set_entity_aliases(entity_id, ["sickness", "Disease", " sickness "])
    assert result["aliases"] == ["sickness"]
    pipeline.run({"id": "a"})
    mentions = _mentions(service, "a")
    assert [text for text, _ in mentions] == ["Disease", "sickness"]
    assert len({parent for _, parent in mentions}) == 1           # both are mentions of one entity
    assert users.entity_aliases(mentions[0][1])["aliases"] == ["sickness"]
    assert focuses.focused_entity_ids() == {mentions[0][1]}

    scheduler.calls.clear()
    users.set_entity_aliases(mentions[0][1], [])                    # removing an alias forces reruns
    assert scheduler.calls and scheduler.calls[0][1]["force_stages"]


def test_starring_an_existing_entity_name_focuses_that_entity(project):
    pm, service, pipeline, users, _scheduler = project
    _sentence(service, "a", "Landa burned the codices.")
    users.declare_entity("Landa", "PERSON", path="a")
    pipeline.run({"id": "a"})
    result = ResearchFocusService(pm, users).set_concept_focus("landa")
    assert result["entity"] and result["focused"]
    assert [f["kind"] for f in ResearchFocusService(pm, users).list_focuses()] == ["entity"]


def test_alias_errors_are_explained(project):
    pm, service, pipeline, users, _scheduler = project
    _sentence(service, "a", "Landa burned the codices.")
    users.declare_entity("Landa", "PERSON", path="a")
    pipeline.run({"id": "a"})
    entity = users.lookup_selection("Landa", path="a")["entities"][0]
    with pytest.raises(ValueError):
        users.set_entity_aliases(entity["artifact_id"], ["x"])
    with pytest.raises(ValueError):
        users.entity_aliases("artifact:missing")


def test_word_pattern_allows_short_endings_only_for_longer_words():
    gold, ai = word_pattern("gold"), word_pattern("AI")
    assert gold.search("a golden age") and gold.search("GOLD") and not gold.search("goldsmiths")
    assert ai.search("Generative AI tools") and not ai.search("aid") and not ai.search("said")
    assert word_pattern("voter turnout").search("voter\nturnouts rose")


def test_vectors_made_before_task_prefixes_are_legacy_not_stale():
    row = {"artifact_id": "s1", "artifact_type": "sentence", "exact_text": "Gold was taxed."}
    current = {"status": "complete", "model_name": NOMIC, "input_hash": embedding_input_hash(NOMIC, row)}
    legacy = {**current, "input_hash": embedding_input_hash(NOMIC, row, with_profile=False)}
    assert vector_state(current, row) == VECTOR_CURRENT
    assert vector_state(legacy, row) == VECTOR_LEGACY
    assert vector_state(legacy, {**row, "exact_text": "Silver was taxed."}) == VECTOR_STALE
    assert vector_state({**current, "status": "pending"}, row) == VECTOR_STALE
    assert vector_state(None, row) == VECTOR_CURRENT
