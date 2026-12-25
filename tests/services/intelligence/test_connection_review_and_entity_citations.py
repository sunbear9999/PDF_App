"""Quick connection review (save as a type, reject, undo, filters) and entities that also cite a source."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactQuery, ArtifactRecord
from core.services.intelligence import connection_review
from core.services.intelligence.artifact_review_queries import editor_context
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entity_citations import cited_entries, citing_entities


@pytest.fixture
def service():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False),
                         get_metadata=lambda key, default=None: metadata.get(key, default),
                         set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    svc = ArtifactService(pm)
    rows = [ArtifactRecord(artifact_id="sent1", source_id="s", artifact_type="sentence",
                           exact_text="Pedro Couoh of Ixil paid the tribute to the Spanish."),
            ArtifactRecord(artifact_id="sent2", source_id="s", artifact_type="sentence", exact_text="Roys visited Mérida."),
            ArtifactRecord(artifact_id="bib", source_id="s", artifact_type="citation_entry",
                           exact_text="LCN. Latin American Library collection."),
            ArtifactRecord(artifact_id="bib2", source_id="s", artifact_type="citation_entry", exact_text="Roys, R. 1939.")]
    for identity, name, kind in (("pedro", "Pedro Couoh", "PERSON"), ("ixil", "Ixil", "LOCATION"),
                                 ("roys", "Roys", "PERSON"), ("merida", "Mérida", "LOCATION"), ("lcn", "LCN", "ORG")):
        rows.append(ArtifactRecord(artifact_id=identity, artifact_type="entity", exact_text=name,
                                   metadata={"entity_type": kind, "mention_count": 3}))
    svc.db.upsert_artifacts(rows)
    yield svc
    pm._conn.close()


def link(service, a, b, kind, sentence):
    service.link_artifacts(a, b, kind, confidence=0.6, metadata={"reason": {"rule": "same_sentence"}},
                           evidence_artifact_ids=[sentence], producer_version="2.1")


def test_queue_cycles_with_connection_and_entity_type_filters(service):
    link(service, "pedro", "ixil", "co_occurs_with", "sent1")
    link(service, "pedro", "ixil", "affiliation_candidate", "sent1")
    link(service, "roys", "merida", "co_occurs_with", "sent2")
    assert service.next_connection()["remaining"] == 3
    assert service.next_connection(edge_types=["affiliation_candidate"])["remaining"] == 1
    only = service.next_connection(entity_types=["LOCATION"], edge_types=["co_occurs_with"])
    assert only["remaining"] == 2
    first = service.next_connection()["card"]
    assert service.next_connection(excluded=[first["assertion_id"]])["card"]["assertion_id"] != first["assertion_id"]


def test_card_marks_both_entities_in_the_sentence(service):
    link(service, "pedro", "ixil", "co_occurs_with", "sent1")
    card = service.next_connection()["card"]
    marked = [card["sentence"][a:b] for a, b in card["spans"]]
    assert marked == ["Pedro Couoh", "Ixil"]
    assert [e["type"] for e in card["entities"]] == ["Person", "Place"]
    assert "member_of" in card["types"]


def test_save_as_another_type_adds_a_confirmed_link_and_undo_removes_it(service):
    link(service, "pedro", "ixil", "co_occurs_with", "sent1")
    card = service.next_connection()["card"]
    result = service.save_connection(card["assertion_id"], "member_of")
    states = dict(service.db._conn.execute("SELECT edge_type, review_state FROM intelligence_edge_assertions").fetchall())
    assert states == {"co_occurs_with": "corrected", "member_of": "verified"}
    assert service.next_connection()["remaining"] == 0
    service.undo_connection(card["assertion_id"], json.loads(json.dumps(result["receipt"])))
    states = dict(service.db._conn.execute("SELECT edge_type, review_state FROM intelligence_edge_assertions").fetchall())
    assert states == {"co_occurs_with": "unreviewed", "member_of": "rejected"}
    assert service.next_connection()["remaining"] == 1


def test_save_as_same_type_verifies_and_reject_rejects(service):
    link(service, "pedro", "ixil", "affiliation_candidate", "sent1")
    link(service, "roys", "merida", "co_occurs_with", "sent2")
    first = service.next_connection(edge_types=["affiliation_candidate"])["card"]
    service.save_connection(first["assertion_id"], "affiliation_candidate")
    second = service.next_connection()["card"]
    service.reject_connection(second["assertion_id"])
    states = {row[0]: row[1] for row in service.db._conn.execute("SELECT edge_type, review_state FROM intelligence_edge_assertions")}
    assert states == {"affiliation_candidate": "verified", "co_occurs_with": "rejected"}
    with pytest.raises(ValueError, match="already reviewed"):
        service.save_connection(second["assertion_id"], "related_to")
    with pytest.raises(ValueError, match="registered"):
        service.save_connection(first["assertion_id"], "bogus")


def test_plugins_add_connection_types_and_lose_them_on_unload():
    connection_review.register_connection_type("treaty_party", "Party to a treaty", plugin_id="law")
    assert connection_review.connection_types()["treaty_party"] == "Party to a treaty"
    connection_review.remove_by_plugin("law")
    assert "treaty_party" not in connection_review.connection_types()


def test_entity_keeps_its_type_and_also_cites_an_entry_with_undo(service):
    result = service.set_entity_citation("lcn", "bib")
    assert service.db.get_artifact("lcn")["metadata"]["entity_type"] == "ORG"
    assert cited_entries(service.db, ["lcn"])["lcn"]["artifact_id"] == "bib"
    assert citing_entities(service.db, ["bib"])["bib"][0]["exact_text"] == "LCN"
    page = service.db.query_entities(ArtifactQuery(text="LCN"))
    assert not page["items"]                       # no mentions: not listed, but the role is kept
    service.set_entity_citation("lcn", "bib2")
    assert cited_entries(service.db, ["lcn"])["lcn"]["artifact_id"] == "bib2"
    cleared = service.set_entity_citation("lcn", None)
    assert cited_entries(service.db, ["lcn"]) == {}
    with pytest.raises(ValueError, match="Newer changes"):
        service.execute_review_command("lcn", "undo", receipt=result["receipt"])   # older decision
    service.execute_review_command("lcn", "undo", receipt=json.loads(json.dumps(cleared["receipt"])))
    assert cited_entries(service.db, ["lcn"])["lcn"]["artifact_id"] == "bib2"


def test_inspector_offers_entries_and_saving_the_choice_sets_the_role(service):
    context = editor_context(service, service.db.get_artifact("lcn"), search="LCN")
    assert context["citation_choices"][0][0] == "bib" and context["citation_target"] is None
    service.apply_artifact_edit("lcn", {}, citation_changed=True, citation_target="bib")
    assert editor_context(service, service.db.get_artifact("lcn"))["citation_target"] == "bib"


def test_entity_pages_carry_the_cited_entry(service):
    service.db.upsert_artifacts([ArtifactRecord(artifact_id="m", source_id="s", artifact_type="entity_mention",
                                                parent_artifact_id="lcn", exact_text="LCN")])
    service.set_entity_citation("lcn", "bib")
    row = service.db.query_entities(ArtifactQuery(text="LCN"))["items"][0]
    assert row["metadata"]["cited_entry"]["artifact_id"] == "bib"


def test_merge_suggestions_rank_similar_names_of_the_same_type(service):
    from core.services.intelligence.merge_suggestions import compare
    rows = [("spain", "Spain", "LOCATION", 7), ("new_spain", "New Spain", "LOCATION", 17), ("king", "the King of Spain", "ORG", 1),
            ("espana", "España", "LOCATION", 2), ("ttt", "The Spain", "LOCATION", 1), ("lac", "Latin American Collection", "ORG", 4),
            ("lac2", "LAC", "ORG", 9), ("x", "Portugal", "LOCATION", 50)]
    service.db.upsert_artifacts([ArtifactRecord(artifact_id=i, artifact_type="entity", exact_text=n, normalized_key=n.casefold(),
                                                metadata={"entity_type": k, "mention_count": c}) for i, n, k, c in rows])
    found = service.merge_suggestions("spain")["items"]
    names = [item["name"] for item in found]
    assert names[0] == "The Spain" and "New Spain" in names
    assert "the King of Spain" not in names and "Portugal" not in names       # other type / unrelated
    assert "Same name" in found[0]["reason"] and "contains" in found[names.index("New Spain")]["reason"]
    assert [item["name"] for item in service.merge_suggestions("lac2")["items"]] == ["Latin American Collection"]
    assert compare("Mérida", "Merida")[0] == 1.0 and compare("Farriss", "Farris")[0] > 0.6
    assert compare("Roys", "Ruiz") is None
    service.never_merge_entities("spain", "new_spain")
    assert "New Spain" not in [item["name"] for item in service.merge_suggestions("spain")["items"]]
