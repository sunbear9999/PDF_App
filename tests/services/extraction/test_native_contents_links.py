"""Native contents destinations resolve repeated titles without guessing."""
import fitz
import pytest
import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.extraction.structure.toc import parse_entries, resolve_entries
from test_document_structure import block, prepare


@pytest.mark.parametrize("target_y, expected", [(110, 110), (250, 250), (0, None)])
def test_actual_pdf_contents_links_disambiguate_same_page_headings(tmp_path, target_y, expected):
    path = tmp_path / "contents.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Contents", fontsize=18)
        pdf[0].insert_text((72, 110), "Overview ........ 2")
        pdf.new_page().insert_text((72, 110), "Overview", fontsize=18)
        pdf[1].insert_text((72, 150), "The first section describes observations from the archive.")
        pdf[1].insert_text((72, 250), "Overview", fontsize=18)
        pdf[1].insert_text((72, 290), "The second section discusses the experimental results.")
        # An outline establishes body headings even on a short first chapter page.
        pdf.set_toc([[1, "Overview", 2, 110], [1, "Overview", 2, 250]])
        pdf[0].insert_link({"kind": fitz.LINK_GOTO, "from": pdf[0].search_for("Overview")[0],
                            "page": 1, "to": fitz.Point(72, target_y)})
        pdf.save(path)
    blocks = prepare(PDFLayoutParser().parse(str(path), "doc"))
    entries = [entry for b in blocks for entry in b.structure.get("toc_entries", [])]
    assert len(entries) == 1
    if expected is None:
        assert entries[0]["target_block_id"] is None
    else:
        target = next(b for b in blocks if b.block_id == entries[0]["target_block_id"])
        assert target.page_num == 1 and abs(target.bbox[3] - expected) < 6
        assert entries[0]["reason"] == "native heading destination"
    _check_published_navigation(path, blocks, entries[0], expected)


def _check_published_navigation(path, blocks, entry, expected):
    from core.db.intelligence_db import IntelligenceDB
    from core.services.intelligence.artifact_service import ArtifactService
    from core.services.intelligence.document_links import DocumentLinkService
    from core.services.intelligence.structure_publication import publish
    source = {"id": "doc", "path": str(path), "source_type": "pdf"}
    with closing(sqlite3.connect(":memory:")) as conn:
        pm = SimpleNamespace(_conn=conn, db_lock=threading.RLock(),
                             get_source_record=lambda _: source)
        pm.db_intelligence = IntelligenceDB(pm)
        pm.db_intelligence.init_tables()
        artifacts = ArtifactService(pm)
        publish(artifacts, source, blocks)
        extraction = SimpleNamespace(get_cached_block_snapshot=lambda _: {"blocks": blocks})
        links = DocumentLinkService(pm, artifacts, extraction).page_links("doc", [0])
        canonical = [link for link in links if link["kind"] == "toc"]
        if expected is None:
            assert canonical == []
        else:
            assert len(canonical) == 1
            assert canonical[0]["preview_text"] == "Overview"
            assert canonical[0]["target_page"] == 1
            assert abs(canonical[0]["target_rects"][0][3] - expected) < 6
            artifact = artifacts.db.get_artifact(canonical[0]["source_artifact_id"])
            assert artifact["metadata"]["resolution_reason"] == entry["reason"]


def test_separate_page_number_column_carries_destination():
    title = block("Survey", 0, structure={"region": "contents", "line_rects": [[50, 100, 90, 115]]})
    number = block("2", 0, 1, structure={"region": "contents", "line_rects": [[300, 100, 310, 115]],
        "native_links": [{"char_start": 0, "char_end": 1, "target_page": 1, "target_point": [50, 100]}]})
    target = block("A longer survey heading", 1, kind="heading", structure={
        "region": "body", "line_rects": [[50, 95, 220, 115]]})
    entries = parse_entries([title, number])
    resolve_entries(entries, [target], {}, [title, number, target])
    assert len(entries) == 1
    assert entries[0]["target_block_id"] == target.block_id


@pytest.mark.parametrize("failure", ["overlap", "conflicting_links", "outside_span"])
def test_native_contents_evidence_never_selects_an_ambiguous_target(failure):
    link = {"char_start": 0, "char_end": 6, "target_page": 1, "target_point": [50, 100]}
    source = block("Survey ... 2\nOther ... 3", 0, structure={"native_links": [link]})
    first = block("Survey", 1, kind="heading", structure={"line_rects": [[50, 95, 150, 115]]})
    second = block("Survey", 1, 1, "heading", structure={
        "line_rects": [[50, 95 if failure == "overlap" else 195, 150, 215]]})
    if failure == "conflicting_links":
        source.structure["native_links"].append({**link, "target_point": [50, 200]})
    elif failure == "outside_span":
        link.update(char_start=13, char_end=18)
    entries = [{"block_id": source.block_id, "char_start": 0, "char_end": 12,
                "title": "Survey", "page_label": "2", "target_block_id": None}]
    resolve_entries(entries, [first, second], {}, [source, first, second])
    assert entries[0]["target_block_id"] is None
