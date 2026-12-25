"""Publication rollback, stored parent semantics and old/new canonical counts."""
from contextlib import nullcontext
import pytest

from core.models.intelligence_models import ArtifactRecord, EntityMention
from core.models.producer_contract import ProducerCancelled
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.entities.publish import (
    MentionPublisher, canonical_entity_id, rebuild_canonical, rebuild_published,
)
from core.services.intelligence.entities.retirement import retire
from tools.extraction_eval.pipeline_run import _memory_project


def _fixture():
    manager = _memory_project()
    service = ArtifactService(manager)
    db = service.db
    db.upsert_artifact(ArtifactRecord(artifact_id="quote", source_id="source", artifact_type="sentence",
                                     exact_text="Élodie met Noor."))
    mention = EntityMention("Élodie", "PERSON", doc_id="source", sentence_id="s", char_start=0,
                            char_end=6, normalized_key="elodie",
                            metadata={"evidence_artifact_id": "quote"})
    publisher = MentionPublisher(service, {}, {"id": "source"})
    return db, service, publisher, mention


def _finish(db, service, publisher, result, previous):
    retire(service, previous, result.written, rebuild_canonical,
           displaced=result.displaced, rebuilding=result.rebuild)
    rebuild_published(db, result.rebuild, publisher.connection)


def test_move_rebuilds_both_canonical_entities_and_retire_clears_last_owner():
    db, service, publisher, mention = _fixture()
    first = publisher.publish([mention], {}, lambda: False)
    _finish(db, service, publisher, first, {})
    mention_id = first.written[0]
    original = canonical_entity_id("PERSON", "elodie")
    previous = {mention_id: db.get_artifact(mention_id)}
    mention.entity_type = "ORG"
    moved = publisher.publish([mention], previous, lambda: False)
    _finish(db, service, publisher, moved, previous)
    destination = canonical_entity_id("ORG", "elodie")
    assert db.get_artifact(mention_id)["parent_artifact_id"] == destination
    assert db.get_artifact(original)["metadata"]["mention_count"] == 0
    assert db.get_artifact(destination)["metadata"]["mention_count"] == 1
    retire(service, {mention_id: db.get_artifact(mention_id)}, [], rebuild_canonical)
    assert db.get_artifact(destination)["metadata"]["mention_count"] == 0


def test_reviewed_mention_keeps_its_parent_span_and_link_on_rerun():
    db, service, publisher, mention = _fixture()
    first = publisher.publish([mention], {}, lambda: False)
    _finish(db, service, publisher, first, {})
    mention_id = first.written[0]
    db.save_artifact_revision(mention_id, review_state="verified")
    saved = db.get_artifact(mention_id)
    mention.entity_type = "ORG"
    result = publisher.publish([mention], {mention_id: saved}, lambda: False)
    _finish(db, service, publisher, result, {mention_id: saved})
    row = db.get_artifact(mention_id)
    assert (row["review_state"], row["parent_artifact_id"], row["locator"], row["exact_text"]) == (
        "verified", saved["parent_artifact_id"], saved["locator"], "Élodie")
    assert {edge["target_artifact_id"] for edge in db.list_edges(mention_id)
            if edge["edge_type"] == "mention_of"} == {saved["parent_artifact_id"]}


def test_edge_failure_rolls_back_mention_artifact_and_fts(monkeypatch):
    db, service, publisher, mention = _fixture()
    original = service.link_artifacts

    def failed(*args, **kwargs):
        original(*args, **kwargs)
        raise ValueError("forced edge failure")

    monkeypatch.setattr(service, "link_artifacts", failed)
    with pytest.raises(ValueError, match="forced edge failure"):
        publisher.publish([mention], {}, lambda: False)
    assert service.get_all_artifacts("source", {"artifact_type": "entity_mention"}) == []
    assert db._conn.execute("SELECT COUNT(*) FROM intelligence_artifacts_fts").fetchone()[0] == 1


def _snapshot(db, service, result):
    rows = [db.get_artifact(identity) for identity in result.written]
    return (
        [(row["artifact_id"], row["exact_text"], row["locator"], row["metadata"],
          row["parent_artifact_id"]) for row in rows],
        [(edge["edge_id"], edge["edge_type"], edge["source_artifact_id"], edge["target_artifact_id"])
         for row in service.get_all_artifacts("source", {"artifact_type": "entity_mention"})
         for edge in db.list_edges(row["artifact_id"])],
    )


def test_bounded_batches_match_row_at_a_time_publication(monkeypatch):
    db, service, publisher, mention = _fixture()
    with monkeypatch.context() as patch:
        patch.setattr(db, "entity_publication_batch", lambda _: nullcontext())
        control = publisher.publish([mention], {}, lambda: False)
        _finish(db, service, publisher, control, {})
        expected = _snapshot(db, service, control)

    db, service, publisher, mention = _fixture()
    result = publisher.publish([mention], {}, lambda: False)
    _finish(db, service, publisher, result, {})
    assert _snapshot(db, service, result) == expected


def test_publication_cannot_write_into_a_replacement_connection(monkeypatch):
    db, _, publisher, mention = _fixture()
    with monkeypatch.context() as patch:
        patch.setattr(db.manager, "_conn", object())
        with pytest.raises(ProducerCancelled, match="Project changed"):
            publisher.publish([mention], {}, lambda: False)
