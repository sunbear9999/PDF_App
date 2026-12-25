"""The entity-name index follows the entities: adds, renames, merges away, retirements, wipes."""
from core.services.intelligence.entity_index_service import EntityIndexService, entity_text
from core.services.intelligence.processing_policy_service import ProcessingPolicyService
from core.services.intelligence import semantic_merge
from core.services.intelligence.merge_suggestions import merge_queue
from core.services.intelligence.artifact_service import ArtifactService
from tests.services.intelligence.vector_fakes import FakeLLM, Project, add_entity


def _setup():
    pm, llm = Project(), FakeLLM()
    add_entity(pm, "e1", "Crow Tribe", "ORG", aliases=["Crow Nation"])
    add_entity(pm, "e2", "Supreme Court", "ORG")
    add_entity(pm, "e3", "Clayvin Herrera", "PERSON")
    return pm, llm, EntityIndexService(pm, llm)


def test_sync_embeds_names_once_with_profile_and_keeps_a_ledger():
    pm, llm, index = _setup()
    assert index.sync() == {"embedded": 3, "deleted": 0, "unchanged": 0, "skipped": 0}
    assert "search_document: crow tribe (organisation); also crow nation" in llm.embedded
    assert llm.entity_collection.count() == 3
    assert {r["artifact_id"] for r in pm.db_intelligence.list_artifact_embeddings("__project__")} == {"e1", "e2", "e3"}
    llm.embedded.clear()
    assert index.sync()["unchanged"] == 3 and llm.embedded == []          # nothing changed, nothing embedded


def test_rename_reembeds_and_merged_or_rejected_entities_leave_the_index():
    pm, llm, index = _setup()
    index.sync()
    db = pm.db_intelligence
    db.save_artifact_revision("e1", exact_text="Apsáalooke Nation")         # user correction
    db.mark_artifact_ids_status(["e2"], "superseded")                       # merged away / retired
    db.save_artifact_revision("e3", review_state="rejected")
    result = index.sync()
    assert result["embedded"] == 1 and result["deleted"] == 2
    assert set(llm.entity_collection.rows) == {"e1"}
    assert "apsáalooke nation" in llm.entity_collection.rows["e1"]["document"].lower()
    assert {r["artifact_id"] for r in db.list_artifact_embeddings("__project__")} == {"e1"}


def test_entities_without_mentions_are_not_indexed():
    pm, llm, index = _setup()
    add_entity(pm, "e4", "Orphan", mentions=0)
    index.sync()
    assert "e4" not in llm.entity_collection.rows


def test_wiped_collection_is_rebuilt():
    pm, llm, index = _setup()
    index.sync()
    llm.entity_collection.rows.clear()
    assert index.sync()["embedded"] == 3


def test_search_and_similar_skip_stale_vectors_and_other_types():
    pm, llm, index = _setup()
    add_entity(pm, "e5", "Crow Nation", "ORG")
    index.sync()
    names = [row["artifact_id"] for row in index.search("crow tribe", top_k=5)]
    assert names[0] == "e1"
    pm.db_intelligence.mark_artifact_ids_status(["e1"], "superseded")      # merged before the next sync
    assert "e1" not in [row["artifact_id"] for row in index.search("crow tribe", top_k=5)]
    near = index.similar_to("e5", top_k=3, entity_types=["ORG"])
    assert all(row["artifact_id"] not in {"e5", "e3"} for row in near)


def test_unavailable_without_ai_and_stage_listener_requests_sync(monkeypatch):
    pm, llm, index = _setup()
    llm.ai_enabled = False
    assert index.sync()["skipped"] == 1
    llm.ai_enabled = True
    calls = []
    monkeypatch.setattr(index, "request_sync", lambda: calls.append(1))
    index._stage_finished("s1", "entity_linking", "complete")
    index._stage_finished("s1", "dates", "complete")
    index._intelligence_changed(type("E", (), {"value": "knowledge_reviewed"})())
    assert len(calls) == 2


def test_entity_text_lists_type_and_aliases():
    row = {"exact_text": "RCV", "metadata": {"entity_type": "LAW", "aliases": ["ranked choice voting", "RCV"]}}
    assert entity_text(row).startswith("RCV (") and "also ranked choice voting" in entity_text(row)


def test_meaning_merge_suggestions_respect_keep_separate():
    pm, llm, index = _setup()
    add_entity(pm, "e5", "Crow Nation", "ORG")
    index.sync()
    service = ArtifactService(pm)
    service.entity_index = index
    found = semantic_merge.suggest(service, index, "e5")
    assert found and found[0]["row"]["artifact_id"] == "e1"
    assert found[0]["reason"].startswith("Similar meaning (cosine")
    pair, remaining = merge_queue(service, mode="meaning")
    assert remaining >= 1 and {pair["source_id"], pair["target_id"]} == {"e1", "e5"}
    pm.db_intelligence._conn.execute(
        "INSERT INTO intelligence_entity_rules(rule_id, rule_type, entity_type, source_key, other_key) "
        "VALUES ('r1','never_merge','ORG','crow nation','crow tribe')")
    assert semantic_merge.suggest(service, index, "e5") == []


def test_meaning_mode_explains_why_it_cannot_run():
    pm, llm, index = _setup()
    assert "not indexed" in semantic_merge.unavailable_reason(index)
    llm.ai_enabled = False
    assert "embedding model" in semantic_merge.unavailable_reason(index)


def test_balanced_plan_indexes_entity_names_for_text_and_media():
    pm = Project()
    policy = ProcessingPolicyService(project_manager=pm)
    for category in ("document", "audio"):
        stages = policy.stages_for_preset("balanced", category, settings={})
        assert "entity_embeddings" in stages
