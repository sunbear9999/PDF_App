"""Subgroups (Yucatec Maya under Maya), connections instead of merges, and names that cite."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.artifact_fields import semantic_fields
from core.models.intelligence_models import ArtifactQuery, ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.decision_queries import candidates
from core.services.intelligence.document_links import DocumentLinkService
from core.services.intelligence.entity_hierarchy import parents, subgroups


@pytest.fixture
def service():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False),
                         get_metadata=lambda key, default=None: metadata.get(key, default),
                         set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    svc = ArtifactService(pm)
    rows = [ArtifactRecord(artifact_id="sent", source_id="s", artifact_type="sentence",
                           exact_text="Juan Pech founded Pech town.")]
    for identity, name, kind, count in (("maya", "Maya", "NORP", 40), ("yuc", "Yucatec Maya", "LOCATION", 6),
                                        ("itza", "Itza Maya", "NORP", 3), ("pech", "Juan Pech", "PERSON", 5),
                                        ("town", "Pech", "LOCATION", 4)):
        rows.append(ArtifactRecord(artifact_id=identity, artifact_type="entity", exact_text=name, normalized_key=name.casefold(),
                                   metadata={"entity_type": kind, "mention_count": count}))
        rows.append(ArtifactRecord(artifact_id="m_" + identity, source_id="s", artifact_type="entity_mention",
                                   parent_artifact_id=identity, exact_text=name, metadata={"evidence_artifact_id": "sent"}))
    svc.db.upsert_artifacts(rows)
    yield svc
    pm._conn.close()


def test_subgroups_stay_their_own_entities_and_show_under_the_umbrella(service):
    service.set_entity_parents(["yuc", "itza"], "maya")
    assert parents(service.db, ["yuc"])["yuc"]["artifact_id"] == "maya"
    assert {g["artifact_id"] for g in subgroups(service.db, ["maya"])["maya"]} == {"yuc", "itza"}
    page = {row["artifact_id"]: row for row in service.db.query_entities(ArtifactQuery(limit=50))["items"]}
    assert {g["artifact_id"] for g in page["maya"]["subgroups"]} == {"yuc", "itza"}
    assert page["yuc"]["metadata"]["parent_entity"]["exact_text"] == "Maya"       # still listed on its own
    assert page["maya"]["subgroups"][0]["mentions"]                                  # expandable to its mentions
    assert service.db.get_artifact("yuc")["metadata"]["entity_type"] == "LOCATION"  # type untouched


def test_subgroup_cycles_are_refused_and_undo_restores(service):
    result = service.set_entity_parent("yuc", "maya")
    with pytest.raises(ValueError, match="its own subgroup"):
        service.set_entity_parent("maya", "yuc")
    service.execute_review_command("yuc", "undo", receipt=json.loads(json.dumps(result["receipt"])))
    assert parents(service.db, ["yuc"]) == {}


def test_connect_instead_of_merge_crosses_types_and_leaves_suggestions(service):
    assert any(item["artifact_id"] == "town" for item in candidates(service, "pech", "entity_connect")["items"])
    assert not any(item["artifact_id"] == "town" for item in candidates(service, "pech", "entity_merge")["items"])
    service.connect_entities("pech", "town", "related_to")
    row = service.db._conn.execute("SELECT edge_type, review_state, evidence_artifact_id FROM intelligence_edge_assertions "
                                   "WHERE source_artifact_id='pech'").fetchone()
    assert row == ("related_to", "verified", "sent")
    from core.services.intelligence.merge_suggestions import compare
    assert compare("Juan Pech", "Pech")                 # would be suggested by name …
    service.db.upsert_artifacts([ArtifactRecord(artifact_id="pech2", artifact_type="entity", exact_text="Pech",
                                                metadata={"entity_type": "PERSON", "mention_count": 1})])
    assert [i["name"] for i in service.merge_suggestions("pech")["items"]] == ["Pech"]   # … only the unrelated one
    with pytest.raises(ValueError, match="registered"):
        service.connect_entities("pech", "town", "bogus")


def test_a_name_that_cites_is_also_a_citation_link_on_hover(service):
    service.db.upsert_artifacts([ArtifactRecord(artifact_id="bib", source_id="s", artifact_type="citation_entry",
                                                exact_text="Pech, J. 1650. Chronicle.", locator={"page": 9})])
    service.set_entity_citation("pech", "bib")
    links = DocumentLinkService(SimpleNamespace(), service, None)
    hits = links._name_citations(None, [{"page": 1, "rects": [[0, 0, 1, 1]], "source_artifact_id": "m_pech",
                                         "cited_entry_id": "bib"}], {}, "s")
    assert hits[0]["kind"] == "citation" and hits[0]["target_artifact_id"] == "bib" and hits[0]["target_page"] == 9
    assert "Chronicle" in hits[0]["preview_text"]


def test_type_correction_shows_readable_names():
    field = next(f for f in semantic_fields({"artifact_type": "entity"}) if f.path == "metadata.entity_type")
    labels = dict(field.choice_labels)
    assert labels["NORP"] == "Group (NORP)" and labels["LOCATION"] == "Place (LOCATION)"
