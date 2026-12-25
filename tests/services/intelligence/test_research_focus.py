"""Research focus (★): explicit, survives rebuilds and merges, never changes types, travels in packs."""
import json
import zipfile

from core.models.intelligence_models import ArtifactQuery
from core.services.intelligence.entity_index_service import EntityIndexService
from core.services.intelligence.research_focus_pack import ResearchFocusPack
from core.services.intelligence.research_focus_service import CONCEPT_TYPE, ResearchFocusService
from tests.services.intelligence.vector_fakes import FakeLLM, Project, add_entity


class Signal:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class Bus:
    def __init__(self):
        self.intelligence_state_changed = Signal()


def _setup():
    pm = Project()
    pm.bus = Bus()
    add_entity(pm, "e1", "Crow Tribe", "ORG", mentions=9)
    add_entity(pm, "e2", "Supreme Court", "ORG", mentions=5)
    add_entity(pm, "e3", "Clayvin Herrera", "PERSON", mentions=2)
    return pm, ResearchFocusService(pm)


def test_entity_focus_is_listed_emits_and_never_changes_the_type():
    pm, service = _setup()
    service.set_entity_focus("e3")
    [focus] = service.list_focuses()
    assert (focus["entity_id"], focus["label"], focus["type_label"], focus["missing"]) == \
        ("e3", "Clayvin Herrera", "Person", False)
    assert pm.db_intelligence.get_artifact("e3")["metadata"]["entity_type"] == "PERSON"
    assert pm.bus.intelligence_state_changed.calls[-1][0].value == "research_focus_changed"
    service.set_entity_focus("e3", False)
    assert service.list_focuses() == []


def test_focus_follows_a_merge_and_a_rebuild_under_a_new_id():
    pm, service = _setup()
    db = pm.db_intelligence
    service.set_entity_focus("e2")
    db.mark_artifact_ids_status(["e2"], "superseded")
    db.record_artifact_alias("e2", "e1", "migrated")
    assert service.focused_entity_ids() == {"e1"}                  # merged into Crow Tribe
    service.set_entity_focus("e3")
    db.mark_artifact_ids_status(["e3"], "superseded")             # rebuilt: same key and type, new id
    add_entity(pm, "e3b", "Clayvin Herrera", "PERSON", mentions=4)
    assert service.focused_entity_ids() == {"e1", "e3b"}
    db.mark_artifact_ids_status(["e3b"], "superseded")             # gone for good: reported, not dropped
    assert {f["label"]: f["missing"] for f in service.list_focuses()} == {"Crow Tribe": False, "Clayvin Herrera": True}


def test_two_focuses_merged_into_one_entity_list_once_and_clear_together():
    pm, service = _setup()
    db = pm.db_intelligence
    service.set_entity_focuses(["e1", "e2"])
    db.mark_artifact_ids_status(["e2"], "superseded")
    db.record_artifact_alias("e2", "e1", "migrated")
    assert [f["entity_id"] for f in service.list_focuses()] == ["e1"]
    service.set_entity_focus("e1", False)
    assert service.list_focuses() == []


def test_concept_focus_is_indexed_by_meaning_beside_entities():
    pm, service = _setup()
    llm = FakeLLM()
    index = EntityIndexService(pm, llm)
    index.register_item_source("research_focus", service.concept_items)
    rule_id = service.set_concept_focus("  Voter   turnout ", threshold=0.7)["rule_id"]
    assert service.set_concept_focus("voter turnout")["rule_id"] == rule_id        # one per text
    index.sync()
    concept = f"concept:{rule_id}"
    assert llm.entity_collection.rows[concept]["metadata"]["entity_type"] == CONCEPT_TYPE
    service.clear_focus(rule_id)
    assert index.sync()["deleted"] == 1 and concept not in llm.entity_collection.rows


def test_focus_filter_facet_and_focus_first_sort_page_correctly():
    pm, service = _setup()
    db = pm.db_intelligence
    service.set_entity_focus("e3")
    base = dict(artifact_types=["entity"], current_only=True)
    page = db.query_artifacts(ArtifactQuery(**base, order_by="focus_first", limit=1))
    assert [r["artifact_id"] for r in page["items"]] == ["e3"]
    assert page["items"][0]["metadata"].get("research_focus") is True
    rest = db.query_artifacts(ArtifactQuery(**base, order_by="focus_first", limit=5, cursor=page["next_cursor"]))
    assert [r["artifact_id"] for r in rest["items"]] == ["e1", "e2"]               # then by mentions
    only = db.query_artifacts(ArtifactQuery(**base, research_focus=["focus"]))
    assert [r["artifact_id"] for r in only["items"]] == ["e3"]
    counts = db.facet_counts(ArtifactQuery(**base), "research_focus")
    assert counts.get("focus") == 1 and counts.get("other") == 2


def test_pack_round_trip_rebinds_by_key_and_falls_back_to_a_concept(tmp_path):
    pm, service = _setup()
    service.set_entity_focus("e1")
    service.set_concept_focus("voter turnout", threshold=0.7)
    pack = ResearchFocusPack(service)
    items = pack.get_exportable_items()
    assert {i.display_name for i in items} == {"Crow Tribe (Organisation)", "voter turnout (Concept)"}
    data = json.loads(json.dumps(pack.export_items([i.item_id for i in items])))

    other = Project()
    add_entity(other, "x9", "Crow Tribe", "ORG")                    # same entity, different id
    target = ResearchFocusPack(ResearchFocusService(other))
    preview = target.preview_items(data)
    assert {i.item_id for i in preview} == {i.item_id for i in items}
    assert target.import_items(data, [i.item_id for i in preview])
    focuses = {f["label"]: f for f in ResearchFocusService(other).list_focuses()}
    assert focuses["Crow Tribe"]["entity_id"] == "x9"
    assert focuses["voter turnout"]["threshold"] == 0.7

    empty = Project()                                                # no such entity: kept as a concept
    ResearchFocusPack(ResearchFocusService(empty)).import_items(data, [])
    assert {f["kind"] for f in ResearchFocusService(empty).list_focuses()} == {"concept"}
    assert ResearchFocusPack(ResearchFocusService(empty)).preview_items({"version": 99, "focuses": []}) == []
