"""Large sources: keyword index replacement stays cheap and producers see every row."""
import sqlite3
from types import SimpleNamespace

from core.db import intelligence_fts_index
from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService


def _db():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"))
    db = IntelligenceDB(pm)
    db.init_tables()
    pm.db_intelligence = db
    return pm, db


def _sentence(index, text="A sentence about the treaty."):
    return ArtifactRecord(artifact_id=f"sentence:{index}", source_id="s1", artifact_type="sentence",
                          exact_text=f"{text} {index}", status="complete")


def _fts_rows(db, artifact_id):
    return db._conn.execute(
        "SELECT COUNT(*) FROM intelligence_artifacts_fts WHERE artifact_id=?", (artifact_id,)
    ).fetchone()[0]


def test_republishing_replaces_the_keyword_row_by_rowid():
    _pm, db = _db()
    db.upsert_artifact(_sentence(1, "Original wording"))
    db.upsert_artifact(_sentence(1, "Revised wording"))
    assert _fts_rows(db, "sentence:1") == 1
    hits = db._conn.execute(
        "SELECT artifact_id FROM intelligence_artifacts_fts WHERE intelligence_artifacts_fts MATCH 'Revised'"
    ).fetchall()
    assert hits == [("sentence:1",)]


def test_existing_projects_are_backfilled_once():
    pm, db = _db()
    db.upsert_artifact(_sentence(7, "Old text"))
    # Simulate a project written before the rowid map existed.
    db._conn.execute(f"DELETE FROM {intelligence_fts_index.MAP_TABLE}")
    db._conn.execute("DELETE FROM intelligence_schema_migrations WHERE version=?",
                     (intelligence_fts_index.MIGRATION_VERSION,))
    IntelligenceDB(pm).init_tables()
    db.upsert_artifact(_sentence(7, "New text"))
    assert _fts_rows(db, "sentence:7") == 1


def test_producers_read_past_the_old_row_caps():
    pm, db = _db()
    db.upsert_artifacts([_sentence(index) for index in range(1200)])
    service = ArtifactService(project_manager=pm)
    capped = service.get_artifacts("s1", {"artifact_type": "sentence", "status": "complete", "limit": 1000})
    every = service.get_all_artifacts("s1", {"artifact_type": "sentence", "status": "complete", "limit": 1000})
    assert len(capped) == 1000
    assert len(every) == 1200
