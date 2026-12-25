import sqlite3
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from gui.components.intelligence_overview import IntelligenceOverview

APP = QApplication.instance() or QApplication([])


def test_source_overview_counts_canonical_entities_and_excludes_retired_mentions():
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:"))
    db = IntelligenceDB(pm)
    db.init_tables()
    try:
        db.upsert_artifact(ArtifactRecord(artifact_id="entity", artifact_type="entity"))
        for identity, source, status, review in [("a1", "a", "complete", "unreviewed"),
                                                ("a2", "a", "superseded", "unreviewed"),
                                                ("a3", "a", "complete", "rejected"),
                                                ("b1", "b", "complete", "verified")]:
            db.upsert_artifact(ArtifactRecord(artifact_id=identity, artifact_type="entity_mention",
                source_id=source, parent_artifact_id="entity", status=status, review_state=review))
        counts = db.artifact_counts("a")
        assert counts["canonical_entities"] == 1
        assert counts["current_by_type"]["entity_mention"] == 1
        assert counts["current_total"] == 1 and counts["total"] == 3
        assert db.artifact_counts()["canonical_entities"] == 1
    finally:
        pm._conn.close()


def test_overview_explains_counts_and_separates_processing_details():
    view = IntelligenceOverview(SimpleNamespace())
    view.show_snapshot({"counts": {"total": 27000, "current_total": 19000,
        "canonical_entities": 300, "current_by_type": {"entity_mention": 4000, "document_note": 50}}})
    assert view.values["entities"].text() == "300"
    assert view.values["mentions"].text() == "4,000"
    assert "not all distinct entities" in view.summary.text()
    assert view.details.isHidden()
    view.disclosure.setChecked(True)
    assert not view.details.isHidden()
    view.deleteLater()
