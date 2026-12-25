"""Complete scoped occurrence/history access and isolated browser preferences."""
import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest
from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord, ArtifactQuery, StageRunQuery, SourceScope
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


def test_entity_occurrences_traverse_beyond_preview_and_keep_source_scope(service):
    service.db.upsert_artifact(ArtifactRecord(artifact_id="person", artifact_type="entity", exact_text="Alice"))
    service.db.upsert_artifacts([ArtifactRecord(artifact_id=f"mention:{i:03}", source_id="a" if i < 131 else "b",
        artifact_type="entity_mention", parent_artifact_id="person", exact_text=f"Alice occurrence {i}") for i in range(155)])
    query = ArtifactQuery(source_scope=SourceScope(source_ids=["a"]), limit=50)
    identities = []
    while True:
        page = service.query_occurrences("person", query)
        identities.extend(row["artifact_id"] for row in page["items"])
        assert all(row["source_id"] == "a" for row in page["items"])
        if not page["next_cursor"]:
            break
        query = replace(query, cursor=page["next_cursor"])
    assert len(identities) == len(set(identities)) == 131
    assert len(service.query_occurrences("person", ArtifactQuery(text="occurrence 0"))["items"]) == 1
    assert not service.query_occurrences("person", ArtifactQuery(source_scope=SourceScope(unresolved_refs=["missing"])))["items"]


def test_citation_occurrences_use_effective_manual_assignment_and_reject_cross_source(service):
    for identity, kind, text in (("entry", "citation_entry", "Example (2020)."),
                                 ("other", "citation_entry", "Other (2021).")):
        service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="a", artifact_type=kind, exact_text=text))
    for index in range(211):
        identity = f"cite:{index:03}"
        service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id="a", artifact_type="in_text_citation", exact_text=f"reference {index}"))
        service.assign_citation(identity, "entry")
    query = ArtifactQuery(limit=100)
    seen = []
    while True:
        page = service.query_occurrences("entry", query)
        seen.extend(row["artifact_id"] for row in page["items"])
        if not page["next_cursor"]:
            break
        query = replace(query, cursor=page["next_cursor"])
    assert len(seen) == len(set(seen)) == 211
    assert not service.query_occurrences("entry", ArtifactQuery(source_scope=SourceScope(source_ids=["b"])))["items"]
    first = service.query_occurrences("entry", ArtifactQuery(limit=10))
    service.assign_citation("cite:000", "other")
    assert service.query_occurrences("entry", ArtifactQuery(limit=10, cursor=first["next_cursor"]))["invalidated"]
    assert service.db.citation_assignments(artifact_ids=["cite:000"])["cite:000"] == "other"
    assert [row["artifact_id"] for row in service.query_occurrences("other")["items"]] == ["cite:000"]


def test_run_history_traverses_every_row_and_invalidates_on_run_edits(service):
    for index in range(1105):
        service.db.record_stage_run(f"run:{index:04}", {"source_id": "a", "stage": "dates", "status": "complete", "created_at": "2026-10-14T12:00:00"})
    query = StageRunQuery(source_scope=SourceScope(source_ids=["a"]), limit=200)
    seen = []
    while True:
        page = service.query_stage_runs(query)
        seen.extend(row["run_id"] for row in page["items"])
        if not page["next_cursor"]:
            break
        query = replace(query, cursor=page["next_cursor"])
    assert len(seen) == len(set(seen)) == 1105
    assert seen == sorted(seen, reverse=True)
    first = service.query_stage_runs(StageRunQuery(limit=10))
    service.db.record_stage_run("run:0000", {"source_id": "a", "stage": "dates", "status": "failed", "error_text": "Missing prerequisite"})
    assert service.query_stage_runs(StageRunQuery(limit=10, cursor=first["next_cursor"]))["invalidated"]
    assert service.query_stage_runs(StageRunQuery(text="Missing prerequisite"))["items"][0]["run_id"] == "run:0000"
    assert service.query_stage_runs(StageRunQuery(source_scope=SourceScope(unresolved_refs=["missing"])))["items"] == []
    assert service.db.stage_run_counts("a") == {"complete": 1104, "failed": 1}


def test_run_cursor_cannot_be_reused_for_another_source_or_changed_filter(service):
    for index in range(4):
        service.db.record_stage_run(str(index), {"source_id": "a", "stage": "claims", "status": "complete"})
    query = StageRunQuery(source_scope=SourceScope(source_ids=["a"]), limit=2)
    first = service.query_stage_runs(query)
    assert service.query_stage_runs(replace(query, cursor=first["next_cursor"], text="claims"))["invalidated"]
    assert service.query_stage_runs(replace(query, cursor=first["next_cursor"], source_scope=SourceScope(source_ids=["b"])))["invalidated"]


def test_browser_preferences_validate_and_reject_changed_project(service):
    project = service.get_browser_preferences()["project_identity"]
    state = {"view_id": "citations", "source_id": "a", "search": "Example", "views": {
        "citations": {"splitter": [200, 600], "expanded": ["entry"], "sort_column": 1, "sort_order": "ascending"}}}
    service.save_browser_preferences(state, expected_project=project)
    assert service.get_browser_preferences()["state"] == state
    with pytest.raises(ValueError, match="Project changed"):
        service.save_browser_preferences({"search": "other-project"}, expected_project=(-1, -1))
    with pytest.raises(ValueError):
        service.save_browser_preferences({"views": ["invalid"]})
    assert service.get_browser_preferences()["state"] == state


def test_rejected_bibliography_is_unmatched_in_all_shared_consumers(service):
    service.db.upsert_artifact(ArtifactRecord(artifact_id="entry", source_id="a", artifact_type="citation_entry", exact_text="Example (2020)."))
    service.db.upsert_artifact(ArtifactRecord(artifact_id="cite", source_id="a", artifact_type="in_text_citation", exact_text="(Example, 2020)", metadata={"assigned_bibliography_artifact_id": "entry"}))
    assert service.db.citation_assignments(artifact_ids=["cite"])["cite"] == "entry"
    service.execute_review_command("entry", "reject")
    assert service.db.citation_assignments(artifact_ids=["cite"])["cite"] is None
    assert service.get_review_queue("citations", "a")["remaining"] == 1
    with pytest.raises(ValueError):
        service.query_occurrences("entry")
