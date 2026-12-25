import sqlite3
from types import SimpleNamespace

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.models.producer_contract import ProducerContext
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.producers.graph_seeds_producer import GraphSeedsProducer, _by_section, _candidates
from core.services.intelligence.argument_citation_evidence import citation_evidence


def test_graph_seed_publishes_with_real_service_and_citation_provenance():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    try:
        for identity, role, text, start, end in [
            ("claim", "claim", "The records support the interpretation of social change.", 0, 60),
            ("evidence", "evidence", "The records show evidence of social change.¹", 60, 120)]:
            loc = {"block_id": "s_p0_b1", "page": 0, "char_start": start, "char_end": end}
            service.db.upsert_artifact(ArtifactRecord(artifact_id="sentence:"+identity, source_id="s",
                artifact_type="sentence", exact_text=text, locator=loc, metadata={"class_label": role}))
            service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="s", artifact_type="argument_unit",
                exact_text=text, parent_artifact_id="sentence:"+identity, locator=loc, metadata={"argument_role": role}))
        service.db.upsert_artifact(ArtifactRecord(artifact_id="marker", source_id="s", artifact_type="note_reference",
            locator={"block_id": "s_p0_b1", "page": 0, "char_start": 110, "char_end": 111}))
        service.db.upsert_artifact(ArtifactRecord(artifact_id="note", source_id="s", artifact_type="document_note"))
        service.link_artifacts("marker", "note", "refers_to_note", created_by="citation_matcher")
        result = GraphSeedsProducer(pm, service, None).run(ProducerContext({}, "s", "graph_seeds", "document", "4.1"))
        assert result.output_ids
        edges = service.db.list_edges("evidence")
        proposal = next(e for e in edges if e["target_artifact_id"] == "claim")
        assert proposal["metadata"]["suggested"] is True
        assert proposal["metadata"]["citation_evidence"] == ["marker", "note"]
        assert all(a["review_state"] == "unreviewed" for a in proposal["assertions"])
        service.db.mark_artifact_ids_status(["note"], "superseded")
        assert not citation_evidence(service, "s", [service.db.get_artifact("evidence")])
    finally:
        pm._conn.close()


def test_long_section_generates_candidates_for_later_arguments():
    units = []
    for i in range(150):
        for role in ("claim", "evidence"):
            units.append({"artifact_id": f"{role}:{i}", "metadata": {"argument_role": role},
                          "exact_text": "The observations show evidence of change.",
                          "locator": {"page": i, "block_id": f"s_p{i}_b1", "char_start": 0 if role == "claim" else 100}})
    candidates = _candidates(_by_section(units))
    assert len({c["supporter"]["artifact_id"] for c in candidates}) == 150
    later = [c for c in candidates if c["supporter"]["artifact_id"] == "evidence:149"]
    assert later and all(int(c["claim"]["artifact_id"].split(":")[1]) >= 145 for c in later)
