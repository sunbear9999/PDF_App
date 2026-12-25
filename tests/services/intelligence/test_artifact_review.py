"""Shared typed review, optimistic edits, undo and resumable issue queues."""
import sqlite3
from types import SimpleNamespace

import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService


@pytest.fixture
def service():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"),
                         get_metadata=lambda key, default=None: metadata.get(key, default),
                         set_metadata=lambda key, value: metadata.__setitem__(key, value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    yield ArtifactService(pm)
    pm._conn.close()


def publish(service, identity="s", kind="sentence", **kwargs):
    service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="a", artifact_type=kind,
        exact_text="The results support a useful observation.", **kwargs))


def test_semantic_save_preserves_identity_quote_and_machine_details(service):
    publish(service, metadata={"class_label": "claim", "producer": {"model_id": "small-model"}, "class_scores": {"claim": 0.8}}, model_name="small-model")
    result = service.execute_review_command("s", "save", expected_revision=1, changes={"metadata": {"class_label": "evidence"}, "confidence": 0.9})
    row = result["row"]
    assert row["review_state"] == "corrected" and row["metadata"]["class_label"] == "evidence"
    assert row["model_name"] == "small-model" and row["metadata"]["producer"]["model_id"] == "small-model"
    assert row["metadata"]["class_scores"] == {"claim": 0.8}
    assert row["exact_text"] == "The results support a useful observation."
    undone = service.execute_review_command("s", "undo", expected_revision=2, receipt=result["receipt"])
    assert undone["row"]["metadata"]["class_label"] == "claim"
    assert undone["row"]["review_state"] == "unreviewed"
    assert len(service.get_revisions("s")) == 2


@pytest.mark.parametrize("changes", [
    {"model_name": "other"}, {"created_by": "other"}, {"exact_text": "invented quote"},
    {"status": "complete"}, {"artifact_type": "entity"}, {"locator": {"page": 9}},
    {"metadata": {"producer": {"model_id": "other"}}}, {"metadata": {"class_scores": {"claim": 1}}},
])
def test_ordinary_commands_cannot_change_machine_or_source_fields(service, changes):
    publish(service)
    with pytest.raises(ValueError):
        service.execute_review_command("s", "save", changes=changes)
    assert service.db.get_artifact("s")["revision"] == 1


def test_old_editor_and_undo_cannot_overwrite_newer_review(service):
    publish(service, metadata={"class_label": "claim"})
    first = service.execute_review_command("s", "verify", expected_revision=1)
    service.execute_review_command("s", "reject", expected_revision=2)
    with pytest.raises(ValueError, match="changed"):
        service.execute_review_command("s", "save", expected_revision=1, changes={"confidence": 0.8})
    with pytest.raises(ValueError, match="newer edit"):
        service.execute_review_command("s", "undo", receipt=first["receipt"])


def test_review_blocks_cross_project_edits(service):
    publish(service)
    with pytest.raises(ValueError, match="Project changed"):
        service.execute_review_command("s", "verify", expected_project=(0, 0))


def test_date_controls_are_validated_against_calendar_and_precision(service):
    publish(service, kind="date_mention", metadata={"normalized_date": "2018", "precision": "year"})
    with pytest.raises(ValueError, match="precision"):
        service.execute_review_command("s", "save", changes={"metadata": {"precision": "day"}})
    with pytest.raises(ValueError, match="invalid day"):
        service.execute_review_command("s", "save", changes={"metadata": {"normalized_date": "2018-02-31", "precision": "day"}})
    result = service.execute_review_command("s", "save", changes={"metadata": {"normalized_date": "2018-02-28", "precision": "day"}})
    assert result["row"]["metadata"]["normalized_date"] == "2018-02-28"


def test_citation_save_and_undo_restore_effective_match(service):
    publish(service, "cite", "in_text_citation")
    publish(service, "entry1", "citation_entry")
    publish(service, "entry2", "citation_entry")
    service.assign_citation("cite", "entry1")
    result = service.execute_review_command("cite", "save", citation_changed=True, citation_target="entry2")
    assert service.db.citation_assignments()["cite"] == "entry2"
    service.execute_review_command("cite", "undo", receipt=result["receipt"])
    assert service.db.citation_assignments()["cite"] == "entry1"


def test_skip_defer_review_and_undo_progress_resume_in_new_service(service):
    for identity in ("first", "second", "third"):
        publish(service, identity, metadata={"class_label": "unknown", "argument_eligible": True})
    loaded = service.get_review_queue("unclassified", "a")
    assert loaded["remaining"] == 3
    first = loaded["row"]["artifact_id"]
    skipped = service.get_review_queue("unclassified", "a", action="skip", artifact_id=first)
    assert skipped["remaining"] == 2 and skipped["row"]["artifact_id"] != first
    resumed = ArtifactService(service.project_manager).get_review_queue("unclassified", "a")
    assert resumed["remaining"] == 2 and resumed["progress"]["skipped_count"] == 1
    current = resumed["row"]
    edited = service.execute_review_command(current["artifact_id"], "save", changes={"metadata": {"class_label": "evidence"}})
    after = service.get_review_queue("unclassified", "a", action="saved", receipt=edited["receipt"])
    assert after["remaining"] == 1 and after["progress"]["receipt"]["artifact_id"] == current["artifact_id"]
    service.execute_review_command(current["artifact_id"], "undo", receipt=after["progress"]["receipt"])
    undo = service.get_review_queue("unclassified", "a", action="undone")
    assert undo["remaining"] == 2
    assert service.get_review_queue("unclassified", "a", action="reset")["remaining"] == 3


def test_unclassified_queue_does_not_include_background_or_other_source(service):
    publish(service, "eligible", metadata={"class_label": "unknown", "argument_eligible": True})
    publish(service, "background", metadata={"class_label": "unknown", "argument_eligible": False})
    service.db.upsert_artifact(ArtifactRecord(artifact_id="other", source_id="b", artifact_type="sentence",
                                            metadata={"class_label": "unknown", "argument_eligible": True}))
    queue = service.get_review_queue("unclassified", "a")
    assert queue["remaining"] == 1 and queue["row"]["artifact_id"] == "eligible"


def test_citation_choices_search_beyond_first_page(service):
    publish(service, "cite", "in_text_citation")
    for index in range(105):
        service.db.upsert_artifact(ArtifactRecord(artifact_id=f"entry:{index}", source_id="a", artifact_type="citation_entry", exact_text=f"Author {index} publication"))
    context = service.get_editor_context(service.db.get_artifact("cite"), search="Author 0 publication")
    assert context["citation_choices"] == [("entry:0", "Author 0 publication")]


def test_human_role_correction_makes_a_misdetected_sentence_eligible(service):
    publish(service, metadata={"class_label": "unknown", "argument_eligible": False})
    row = service.execute_review_command("s", "save", changes={"metadata": {"class_label": "evidence"}})["row"]
    assert row["metadata"]["argument_eligible"] is True
    assert row["metadata"]["eligibility_basis"] == "human_role_assignment"


def test_migration_queue_includes_reviewed_conflicts_but_does_not_falsely_verify_them(service):
    publish(service, review_state="corrected", metadata={"migration_conflict": {"reason": "two candidates"}})
    queue = service.get_review_queue("migration", "a")
    assert queue["remaining"] == 1 and queue["editor_context"]["read_only"]
    with pytest.raises(ValueError, match="source span"):
        service.execute_review_command("s", "verify")
    service.execute_review_command("s", "reject")
    assert service.get_review_queue("migration", "a")["remaining"] == 0


def test_extensions_share_typed_fields_without_unlocking_identity(service):
    service.register_artifact_type("plugin:fact", {"review_fields": [{"path": "metadata.fact_kind", "label": "Fact kind", "kind": "choice", "choices": ["observation", "inference"]}]})
    publish(service, kind="plugin:fact", metadata={"fact_kind": "inference"})
    row = service.execute_review_command("s", "save", changes={"metadata": {"fact_kind": "observation"}})["row"]
    assert row["metadata"]["fact_kind"] == "observation"
    with pytest.raises(ValueError):
        service.execute_review_command("s", "save", changes={"metadata": {"fact_kind": "fabrication"}})
    with pytest.raises(ValueError):
        service.register_artifact_type("bad", {"review_fields": [{"path": "metadata.producer", "label": "Origin"}]})


def test_confirmed_coordinate_repair_is_reversible(service):
    publish(service, locator={"page": 2, "char_start": 3, "char_end": 50})
    with pytest.raises(ValueError, match="Confirm"):
        service.execute_review_command("s", "repair", changes={"locator": {"page": 3}})
    result = service.execute_review_command("s", "repair", changes={"locator": {"page": 3, "char_start": 3, "char_end": 50}}, provenance_confirmed=True)
    assert result["row"]["locator"]["page"] == 3
    assert service.execute_review_command("s", "undo", receipt=result["receipt"])["row"]["locator"]["page"] == 2


def test_extension_queue_keeps_its_registered_source_restriction(service):
    from core.registries.intelligence_review_registry import ReviewIssueSpec
    publish(service, confidence=0.2)
    service.review_registry.register(ReviewIssueSpec("restricted", "Restricted", "Only source b", {"source_scope": {"source_ids": ["b"]}}))
    assert service.get_review_queue("restricted")["remaining"] == 0
    assert service.get_review_queue("restricted", "a")["remaining"] == 0
    service.review_registry.register(ReviewIssueSpec("unresolved", "Unresolved", "Missing source", {"source_scope": {"unresolved_refs": ["missing"]}}))
    assert service.get_review_queue("unresolved", "a")["remaining"] == 0
