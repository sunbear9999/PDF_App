"""Phase 2: typed source anchors and exact, honest artifact navigation.

Uses a generated PDF and an in-memory IntelligenceDB; no project data, no
model and no Qt event loop.
"""
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

import fitz
import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.extraction_models import ExtractedDate, SourceLocation
from core.models.intelligence_models import ArtifactRecord
from core.models.source_anchor_models import NavigationPrecision
from core.services.extraction.date_extraction_service import DateExtractionService
from core.services.extraction.document_extraction_service import DocumentExtractionService
from core.services.extraction.pdf_layout_parser import (
    PDFLayoutParser, block_char_rects, parse_block_id,
)
from core.services.intelligence.anchor_text_locator import (
    find_occurrences, locate_in_block, map_normalized_range,
)
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.pdf_anchor_geometry import PdfAnchorGeometry
from core.services.intelligence.source_anchor_resolver import SourceAnchorResolver

PHRASE = "the court ruled"
FIRST_BLOCK = (
    "The court ruled for the city. Later, the court ruled again on appeal, "
    "and the court ruled firmly."
)


@pytest.fixture()
def pdf_path(tmp_path):
    path = tmp_path / "x.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_textbox(fitz.Rect(72, 72, 300, 200), FIRST_BLOCK, fontsize=11)
    page.insert_textbox(fitz.Rect(72, 400, 520, 500),
                        "Elsewhere the court ruled differently in 1999.", fontsize=11)
    doc.save(str(path))
    return str(path)


class _Project:
    def __init__(self, sources):
        self._conn = sqlite3.connect(":memory:")
        self.db_intelligence = IntelligenceDB(self)
        self.db_intelligence.init_tables()
        self.sources = sources

    def list_sources(self, include_removed=False):
        return [s for s in self.sources if include_removed or not (s.get("state") or {}).get("is_removed")]


class _Extraction:
    def __init__(self, blocks):
        self.blocks = blocks

    def get_blocks(self, doc_id):
        return self.blocks if doc_id == "s1" else []


def _resolver(pdf_path, *, sources=None, blocks=None):
    blocks = PDFLayoutParser().parse(pdf_path, "s1") if blocks is None else blocks
    pm = _Project(sources or [
        # Same basename in another folder: navigation must use the ID.
        {"id": "other", "path": "/elsewhere/x.pdf", "source_type": "pdf"},
        {"id": "s1", "path": pdf_path, "source_type": "pdf"},
    ])
    artifacts = SimpleNamespace(db=pm.db_intelligence)
    resolver = SourceAnchorResolver(pm, artifacts, _Extraction(blocks), PdfAnchorGeometry())
    return resolver, pm.db_intelligence, blocks


def _put(db, artifact_id, **fields):
    fields.setdefault("source_id", "s1")
    fields.setdefault("storage_ref_type", "test")
    fields.setdefault("storage_ref_id", artifact_id)
    db.upsert_artifact(ArtifactRecord(artifact_id=artifact_id, **fields))


def _occurrences(text):
    return find_occurrences(text, PHRASE)


# ---------------------------------------------------------------- geometry

def test_char_geometry_reassembles_every_parser_block(pdf_path):
    blocks = PDFLayoutParser().parse(pdf_path, "s1")
    with fitz.open(pdf_path) as doc:
        for block in blocks:
            page_index, index = parse_block_id(block.block_id)
            text, _rects = block_char_rects(doc.load_page(page_index), index, 0, 1)
            assert text == block.exact_text


def test_repeated_phrase_highlights_the_recorded_occurrence(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    text = blocks[0].exact_text
    hits = _occurrences(text)
    assert len(hits) == 3            # includes one wrapped across a line break
    start, end = hits[2]
    _put(db, "date:third", artifact_type="date_mention", exact_text="context",
         locator={"page": 0, "block_id": blocks[0].block_id,
                  "char_start": start, "char_end": end},
         metadata={"exact_text": text[start:end]})

    target = resolver.resolve("date:third")

    assert target.precision is NavigationPrecision.EXACT
    assert target.source_path == pdf_path        # not /elsewhere/x.pdf
    (span,) = target.spans
    assert (span.char_start, span.char_end) == (start, end)
    with fitz.open(pdf_path) as doc:
        boxes = doc[0].search_for(PHRASE)
    # Third visual occurrence only, not the first match on the page.
    assert len(span.rects) == 1
    assert span.rects[0][0] == pytest.approx(boxes[3].x0, abs=0.5)
    assert span.rects[0][1] == pytest.approx(boxes[3].y0, abs=0.5)


def test_line_wrapped_occurrence_yields_one_rect_per_line(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    start, end = _occurrences(blocks[0].exact_text)[1]
    _put(db, "sent", artifact_type="sentence", exact_text=PHRASE,
         locator={"page": 0, "block_id": blocks[0].block_id,
                  "char_start": start, "char_end": end})
    target = resolver.resolve("sent")
    assert target.precision is NavigationPrecision.EXACT
    assert len(target.spans[0].rects) == 2


# ---------------------------------------------------------- repair/coarse

def test_stale_offset_is_repaired_inside_recorded_block(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    _put(db, "cite", artifact_type="in_text_citation", exact_text="ctx",
         locator={"page": 0, "block_id": blocks[1].block_id, "char_start": 0, "char_end": 4},
         metadata={"raw_text": "1999"})
    target = resolver.resolve("cite")
    assert target.precision is NavigationPrecision.REPAIRED
    span = target.spans[0]
    assert blocks[1].exact_text[span.char_start:span.char_end] == "1999"
    assert span.rects


def test_ambiguous_legacy_artifact_is_coarse_not_guessed(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    _put(db, "legacy", artifact_type="sentence", exact_text=PHRASE,
         locator={"page": 0, "block_id": blocks[0].block_id})
    target = resolver.resolve("legacy")
    assert target.precision is NavigationPrecision.COARSE
    assert target.spans[0].char_start is None
    assert target.spans[0].rects == (tuple(blocks[0].bbox),)


def test_stale_offset_picks_occurrence_nearest_the_old_offset():
    text = "alpha beta. alpha beta. alpha beta."
    located = locate_in_block(text, 13, 15, "alpha beta")
    assert located.precision is NavigationPrecision.REPAIRED
    assert located.char_start == 12


def test_parser_geometry_mismatch_degrades_to_block(pdf_path):
    blocks = PDFLayoutParser().parse(pdf_path, "s1")
    blocks[0].exact_text = blocks[0].exact_text.replace("city", "town")
    resolver, db, _ = _resolver(pdf_path, blocks=blocks)
    start = blocks[0].exact_text.index("town")
    _put(db, "d", artifact_type="date_mention", exact_text="x",
         locator={"page": 0, "block_id": blocks[0].block_id,
                  "char_start": start, "char_end": start + 4},
         metadata={"exact_text": "town"})
    target = resolver.resolve("d")
    assert target.precision is NavigationPrecision.COARSE
    assert target.spans[0].rects == (tuple(blocks[0].bbox),)


# ------------------------------------------------------- entity / spans

def test_entity_mention_maps_sentence_offsets_through_line_wrap(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    raw = blocks[0].exact_text
    sentence_start = raw.index("Later")
    sentence_end = raw.index("firmly.") + len("firmly.")
    sentence_id = f"{blocks[0].block_id}:s1"
    clean = " ".join(raw[sentence_start:sentence_end].split())
    _put(db, ArtifactRecord.stable_id("s1", "sentence", "extraction_sentences", sentence_id),
         artifact_type="sentence", exact_text=clean,
         locator={"page": 0, "block_id": blocks[0].block_id,
                  "char_start": sentence_start, "char_end": sentence_end})
    mention_start = clean.index("court ruled again")
    _put(db, "mention", artifact_type="entity_mention", exact_text="court",
         locator={"sentence_id": sentence_id, "char_start": mention_start,
                  "char_end": mention_start + len("court")})

    target = resolver.resolve("mention")

    span = target.spans[0]
    assert target.precision is NavigationPrecision.EXACT
    assert raw[span.char_start:span.char_end] == "court"
    assert span.char_start == raw.index("court\nruled")


def test_reconstructed_multi_block_sentence_resolves_every_span(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    first, second = blocks[0], blocks[1]
    _put(db, "multi", artifact_type="sentence", exact_text="joined",
         locator={"source_spans": [
             {"page": 0, "block_id": first.block_id, "char_start": 0, "char_end": 15},
             {"page": 0, "block_id": second.block_id, "char_start": 0, "char_end": 9},
         ]})
    target = resolver.resolve("multi")
    assert target.precision is NavigationPrecision.EXACT
    assert [span.quote for span in target.spans] == ["The court ruled", "Elsewhere"]
    assert all(span.rects for span in target.spans)


# ------------------------------------------------------ honest failures

def test_missing_file_and_removed_source_are_not_navigable(pdf_path, tmp_path):
    resolver, db, blocks = _resolver(pdf_path, sources=[
        {"id": "s1", "path": str(tmp_path / "gone.pdf"), "source_type": "pdf"},
        {"id": "s2", "path": pdf_path, "source_type": "pdf", "state": {"is_removed": True}},
    ])
    _put(db, "a", artifact_type="sentence", exact_text="x", locator={"page": 0})
    _put(db, "b", source_id="s2", artifact_type="sentence", exact_text="x", locator={"page": 0})
    for artifact_id in ("a", "b"):
        target = resolver.resolve(artifact_id)
        assert target.precision is NavigationPrecision.MISSING_SOURCE
        assert not target.to_dict()["navigable"]
    assert resolver.resolve("nope").precision is NavigationPrecision.UNRESOLVED


def test_transcript_segment_resolves_to_time_range():
    pm = _Project([{"id": "v", "path": "/media/v.mp4", "source_type": "video"}])
    _put(pm.db_intelligence, "seg", source_id="v", artifact_type="transcript_segment",
         exact_text="hello", locator={"start": 12.5, "end": 15.0, "segment_index": 3})
    target = SourceAnchorResolver(pm, SimpleNamespace(db=pm.db_intelligence)).resolve("seg")
    assert target.precision is NavigationPrecision.EXACT
    assert target.granularity.value == "time_range"
    assert target.spans[0].time_start == 12.5


# ------------------------------------------------------------- producers

def test_date_artifacts_keep_extractor_offsets(pdf_path):
    pm = _Project([{"id": "s1", "path": pdf_path, "source_type": "pdf"}])
    date = ExtractedDate(
        date_id="d1", doc_id="s1", exact_text="1999", normalized_date="1999",
        location=SourceLocation(doc_id="s1", page_num=0, block_id="s1_p0_b1",
                                char_start=41, char_end=45),
    )
    extraction = SimpleNamespace(get_dates=lambda _doc: [date])
    service = ArtifactService(project_manager=pm, document_extraction_service=extraction)
    service.sync_extraction_artifacts("s1", stages=["dates"])
    (row,) = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="date_mention")
    assert row["locator"]["char_start"] == 41
    assert row["locator"]["char_end"] == 45
    assert row["locator"]["coordinate_basis"] == "block_raw_text"


def test_normalized_range_maps_back_over_soft_hyphen():
    raw = "inter­\nnational law"
    assert map_normalized_range(raw, 0, len("international")) == (0, raw.index(" law"))


# ------------------------------------------------------------- end to end

class _JsonCache:
    """Round-trips through JSON like the project store, so typed nested
    fields that are not rebuilt on read show up as failures."""
    def __init__(self):
        self.data = {}

    def get_blocks(self, doc_id, version=None):
        raw = self.data.get(("blocks", doc_id, version))
        return json.loads(raw) if raw else None

    def set_blocks(self, doc_id, blocks, version=None):
        self.data[("blocks", doc_id, version)] = json.dumps(blocks)

    def get(self, doc_id, name, kind, version=None):
        raw = self.data.get((doc_id, name, kind, version))
        return json.loads(raw) if raw else None

    def set(self, doc_id, name, version, kind, value):
        self.data[(doc_id, name, kind, version)] = json.dumps(value)


def test_cached_date_extraction_jumps_to_exact_occurrence(pdf_path):
    des = DocumentExtractionService(SimpleNamespace(), MagicMock(), _JsonCache())
    des.set_layout_parser(PDFLayoutParser())
    des.set_date_extraction_service(DateExtractionService())
    des.get_dates(pdf_path)                       # extract and cache
    pm = _Project([{"id": "s1", "path": pdf_path, "source_type": "pdf"}])
    artifacts = ArtifactService(project_manager=pm, document_extraction_service=des)
    artifacts.sync_extraction_artifacts("s1", stages=["dates"])   # reads the cache
    (row,) = pm.db_intelligence.list_artifacts(source_id="s1", artifact_type="date_mention")

    resolver = SourceAnchorResolver(pm, artifacts, des, PdfAnchorGeometry())
    target = resolver.resolve(row["artifact_id"])

    assert target.precision is NavigationPrecision.EXACT
    # The extractor's recorded span (its year-phrase tier includes "in").
    assert target.spans[0].quote == "in 1999"
    with fitz.open(pdf_path) as doc:
        (box,) = doc[0].search_for("in 1999")
    assert target.spans[0].rects[0][0] == pytest.approx(box.x0, abs=0.5)


def test_confirmed_migration_jumps_to_replacement_span_and_undo_restores_old_span(pdf_path):
    resolver, db, blocks = _resolver(pdf_path)
    block = next(item for item in blocks if FIRST_BLOCK[:20] in item.exact_text)
    normalized = block.exact_text.lower()
    first = normalized.index(PHRASE)
    second = normalized.index(PHRASE,first+1)
    for identity,position in (('old',first),('new',second)):
        _put(db,identity,artifact_type='sentence',exact_text=block.exact_text[position:position+len(PHRASE)],
             locator={'page':block.page_num,'block_id':block.block_id,'char_start':position,'char_end':position+len(PHRASE)},
             metadata={'migration_conflict':{'reason':'two occurrences'}} if identity=='old' else {},
             review_state='corrected' if identity=='old' else 'unreviewed')
    service = ArtifactService(SimpleNamespace(db_intelligence=db))
    saved = service.execute_review_command('old','migration_resolve',payload={'target_id':'new','correspondence_confirmed':True})
    target = resolver.resolve('old')
    assert target.precision == NavigationPrecision.EXACT
    assert target.artifact_id=='old' and target.spans[0].char_start==second
    assert 'confirmed source correspondence' in target.reason
    service.execute_review_command('old','undo',receipt=saved['receipt'])
    assert resolver.resolve('old').spans[0].char_start==first
    db.record_artifact_alias('old','new','migrated')
    db.record_artifact_alias('new','old','migrated')
    assert resolver.resolve('old').precision == NavigationPrecision.UNRESOLVED
    assert 'cycle' in resolver.resolve('old').reason
    db.record_artifact_alias('old','missing','migrated')
    assert resolver.resolve('old').precision == NavigationPrecision.UNRESOLVED
    _put(db,'foreign',artifact_type='sentence',source_id='other')
    db.record_artifact_alias('old','foreign','migrated')
    assert 'different source' in resolver.resolve('old').reason
