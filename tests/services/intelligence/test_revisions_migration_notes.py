"""Phase 2: source revisions, machine history, review migration, notes, quotes."""
import sqlite3
from types import SimpleNamespace

import fitz
import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.models.producer_models import deterministic, identity_of
from core.models.source_anchor_models import NavigationPrecision, revision_id_for
from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.note_artifacts import retire_highlight
from core.services.intelligence.pdf_anchor_geometry import PdfAnchorGeometry
from core.services.intelligence.review_migration import (
    ReviewMigration, citation_key, date_key,
)
from core.services.intelligence.source_anchor_resolver import SourceAnchorResolver


class _Project:
    def __init__(self, sources=None, highlights=None):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self.sources = sources or [{"id": "s1", "path": "/tmp/a.pdf", "source_type": "pdf"}]
        self.highlights = highlights or {}

    def list_sources(self, include_removed=False):
        return list(self.sources)

    def get_source_record_by_path(self, path):
        return next((s for s in self.sources if s["path"] == path), None)

    def get_highlight(self, highlight_id):
        return self.highlights.get(highlight_id)

    def get_source_type(self, _path):
        return "pdf"


def _record(artifact_id, kind="date_mention", text="ctx", **fields):
    return ArtifactRecord(artifact_id=artifact_id, source_id="s1", artifact_type=kind,
                          storage_ref_type="t", storage_ref_id=artifact_id,
                          exact_text=text, **fields)


# --------------------------------------------------------- revisions

def test_artifacts_pin_the_source_revision_they_were_read_from():
    pm = _Project()
    db = pm.db_intelligence
    db.record_source_revision("s1", "a" * 64, "pdf")
    db.upsert_artifact(deterministic("date_extraction").stamp(_record("d1")))
    assert identity_of(db.get_artifact("d1")).source_revision == revision_id_for("a" * 64)


def test_producer_content_change_keeps_old_and_new_as_history():
    db = _Project().db_intelligence
    db.upsert_artifact(deterministic("p").stamp(_record("d1", text="first")))
    db.upsert_artifact(deterministic("p").stamp(_record("d1", text="second")))
    history = db.list_artifact_revisions("d1") if hasattr(db, "list_artifact_revisions") \
        else ArtifactService(project_manager=SimpleNamespace(db_intelligence=db)).get_revisions("d1")
    texts = [item["snapshot"]["exact_text"] for item in history]
    assert "first" in texts and "second" in texts
    assert all(item["created_by"] == "machine:p" for item in history)
    assert db.get_artifact("d1")["revision"] == 2


def test_changed_source_file_downgrades_an_exact_jump(tmp_path):
    path = tmp_path / "x.pdf"
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "The vote happened in 1999.", fontsize=11)
    doc.save(str(path))
    blocks = PDFLayoutParser().parse(str(path), "s1")
    pm = _Project(sources=[{"id": "s1", "path": str(path), "source_type": "pdf"}])
    artifacts = ArtifactService(project_manager=pm)
    pm.db_intelligence.record_source_revision("s1", artifacts.source_input_hash(str(path)))
    start = blocks[0].exact_text.index("1999")
    pm.db_intelligence.upsert_artifact(deterministic("date_extraction").stamp(_record(
        "d1", locator={"page": 0, "block_id": blocks[0].block_id,
                       "char_start": start, "char_end": start + 4},
        metadata={"exact_text": "1999"})))
    resolver = SourceAnchorResolver(pm, artifacts, SimpleNamespace(get_blocks=lambda _d: blocks),
                                    PdfAnchorGeometry())
    assert resolver.resolve("d1").precision is NavigationPrecision.EXACT
    with open(path, "ab") as stream:
        stream.write(b"\n% edited")
    target = resolver.resolve("d1")
    assert target.precision is NavigationPrecision.REPAIRED
    assert "changed after" in target.reason


# ---------------------------------------------------------- migration

def _service():
    pm = _Project()
    return pm.db_intelligence, ArtifactService(project_manager=pm)


def test_reviewed_date_follows_its_occurrence_to_the_new_id():
    db, service = _service()
    db.upsert_artifact(_record("old", metadata={"exact_text": "1999", "normalized_date": "1999"}))
    db.save_artifact_revision("old", metadata={"normalized_date": "1999-05"})
    db.upsert_artifact(_record("new", metadata={"exact_text": "1999", "normalized_date": "1999"}))
    kept = ReviewMigration(service).carry_forward({"old"}, {"new"}, date_key)
    assert kept == set()
    new = db.get_artifact("new")
    assert new["review_state"] == "corrected"
    assert new["metadata"]["normalized_date"] == "1999-05"
    assert db.resolve_artifact_alias("old")["new_artifact_id"] == "new"


def test_ambiguous_reviewed_artifact_is_kept_for_review_not_reset():
    db, service = _service()
    db.upsert_artifact(_record("old", metadata={"exact_text": "1999"}))
    db.save_artifact_revision("old", review_state="verified")
    for name in ("n1", "n2"):
        db.upsert_artifact(_record(name, metadata={"exact_text": "1999"}))
    kept = ReviewMigration(service).carry_forward({"old"}, {"n1", "n2"}, date_key)
    assert kept == {"old"}
    conflict = db.get_artifact("old")["metadata"]["migration_conflict"]
    assert set(conflict["candidate_artifact_ids"]) == {"n1", "n2"}
    assert db.resolve_artifact_alias("old")["status"] == "needs_review"


def test_manual_citation_assignment_survives_id_migration():
    db, service = _service()
    for entry in ("e_old", "e_new"):
        db.upsert_artifact(_record(entry, kind="citation_entry", text="Smith, J. (2018). Law."))
    db.upsert_artifact(_record("c_old", kind="in_text_citation", text="as (Smith, 2018) shows",
                               metadata={"raw_text": "(Smith, 2018)"}))
    service.assign_citation("c_old", "e_old")
    db.save_artifact_revision("e_old", review_state="verified")
    db.upsert_artifact(_record("c_new", kind="in_text_citation", text="as (Smith, 2018) shows",
                               metadata={"raw_text": "(Smith, 2018)"}))
    kept = ReviewMigration(service).carry_forward({"e_old", "c_old"}, {"e_new", "c_new"},
                                                  citation_key)
    assert kept == set()
    assert db.get_artifact("c_new")["metadata"]["assigned_bibliography_artifact_id"] == "e_new"


# --------------------------------------------------------------- notes

def test_user_and_assistant_notes_are_separate_authored_artifacts():
    highlights = {
        "h1": {"id": "h1", "doc_id": "/tmp/a.pdf", "page_num": 0, "text_content": "Quoted",
               "note_content": "My thought"},
        "AINote|x": {"id": "AINote|x", "doc_id": "/tmp/a.pdf", "page_num": 0,
                     "text_content": "Quoted", "note_content": "Assistant thought"},
    }
    pm = _Project(highlights=highlights)
    service = ArtifactService(project_manager=pm)
    service.sync_annotation_artifact("h1")
    service.sync_annotation_artifact("AINote|x")
    notes = {row["storage_ref_id"]: row for row in pm.db_intelligence.list_artifacts(
        source_id="s1", artifact_type="note")}
    assert notes["h1"]["metadata"]["authored_by"] == "user"
    assert identity_of(notes["h1"]).method_kind == "human"
    assert notes["AINote|x"]["metadata"]["authored_by"] == "model"
    assert notes["h1"]["exact_text"] == "My thought"  # never mixed into the quote
    retired = retire_highlight(service, "h1")
    assert len(retired) == 2
    assert pm.db_intelligence.get_artifact(notes["h1"]["artifact_id"])["status"] == "superseded"


# -------------------------------------------------------------- quotes

def _quote_resolver(rows, sources):
    pm = _Project(sources=sources)
    for row in rows:
        pm.db_intelligence.upsert_artifact(row)
    return SourceAnchorResolver(pm, SimpleNamespace(db=pm.db_intelligence))


def test_quote_resolves_when_unique_even_with_duplicate_file_names():
    sources = [{"id": "a", "path": "/one/x.pdf", "source_type": "text"},
               {"id": "b", "path": "/two/x.pdf", "source_type": "text"}]
    rows = [ArtifactRecord(artifact_id="sa", source_id="a", artifact_type="sentence",
                           storage_ref_type="t", storage_ref_id="sa", exact_text="Alpha beta gamma.",
                           locator={"page": 0, "block_id": "a_p0_b0"}),
            ArtifactRecord(artifact_id="sb", source_id="b", artifact_type="sentence",
                           storage_ref_type="t", storage_ref_id="sb", exact_text="Delta epsilon.",
                           locator={"page": 0, "block_id": "b_p0_b0"})]
    target = _quote_resolver(rows, sources).resolve_quote({"doc_name": "x.pdf"}, '"Delta epsilon…"')
    assert target.source_id == "b" and target.navigable


def test_ambiguous_or_missing_quote_is_unresolved():
    sources = [{"id": "a", "path": "/one/x.pdf", "source_type": "text"}]
    rows = [ArtifactRecord(artifact_id=f"s{i}", source_id="a", artifact_type="sentence",
                           storage_ref_type="t", storage_ref_id=f"s{i}", exact_text="Same words.",
                           locator={"page": 0, "block_id": f"a_p0_b{i}"}) for i in range(2)]
    resolver = _quote_resolver(rows, sources)
    assert not resolver.resolve_quote({"doc_name": "x.pdf"}, "Same words").navigable
    assert "2 recorded passages" in resolver.resolve_quote({"doc_name": "x.pdf"}, "Same words").reason
    assert not resolver.resolve_quote({"doc_name": "x.pdf"}, "absent").navigable


def test_rebuild_with_new_date_ids_keeps_the_correction():
    from core.models.extraction_models import ExtractedDate, SourceLocation

    pm = _Project()
    service = ArtifactService(project_manager=pm)
    old = ExtractedDate("uuid4-random", "s1", "1999", "1999", context_text="In 1999 the vote",
                        location=SourceLocation("s1", 0, block_id="s1_p0_b0"))
    new = ExtractedDate("stable-id", "s1", "1999", "1999", context_text="In 1999 the vote",
                        location=SourceLocation("s1", 0, char_start=3, char_end=7,
                                                block_id="s1_p0_b0"))
    current = {"dates": [old]}
    service.document_extraction_service = SimpleNamespace(get_dates=lambda _d: current["dates"])
    service.sync_extraction_artifacts("s1", stages=["dates"])
    (old_row,) = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="date_mention")
    pm.db_intelligence.save_artifact_revision(
        old_row["artifact_id"], metadata={"normalized_date": "1999-11-07"})

    current["dates"] = [new]
    service.sync_extraction_artifacts("s1", stages=["dates"])
    rows = {row["storage_ref_id"]: row for row in pm.db_intelligence.list_artifacts(
        source_id="s1", artifact_type="date_mention")}
    assert rows["uuid4-random"]["status"] == "superseded"
    assert rows["stable-id"]["metadata"]["normalized_date"] == "1999-11-07"
    assert rows["stable-id"]["review_state"] == "corrected"
    assert rows["stable-id"]["locator"]["char_start"] == 3  # new offsets kept


def test_data_rows_resolve_as_coarse_row_locations():
    pm = _Project(sources=[{"id": "d1", "path": "/data/x.csv", "source_type": "csv"}])
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id="r", source_id="d1", artifact_type="table_row", storage_ref_type="t",
        storage_ref_id="r", exact_text="City: Austin", locator={"row_index": 4}))
    target = SourceAnchorResolver(pm, SimpleNamespace(db=pm.db_intelligence)).resolve("r")
    assert target.navigable and target.precision is NavigationPrecision.COARSE
    assert "row 5" in target.reason and target.granularity.value == "row"
