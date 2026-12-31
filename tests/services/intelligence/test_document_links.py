"""Canonical reading links: real PDF spans, review state and worker lifecycle."""
import sqlite3
import threading
from types import SimpleNamespace

import fitz
import pytest

from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.document_links import DocumentLinkService
from core.services.intelligence.review_migration import ReviewMigration, citation_key


@pytest.fixture
def links(tmp_path):
    path = tmp_path / 'reading.pdf'
    with fitz.open() as document:
        document.new_page().insert_text((72, 72), 'An observation.1')
        document.new_page().insert_text((72, 72), '1. Literal <note> commentary about the observation.')
        document[0].insert_link({'kind': fitz.LINK_GOTO, 'from': fitz.Rect(72, 90, 100, 105),
                                 'page': 1, 'to': fitz.Point(72, 72)})
        document.save(path)
    blocks = PDFLayoutParser().parse(str(path), 's')
    source = {'id': 's', 'path': str(path), 'source_type': 'pdf'}
    pm = SimpleNamespace(_conn=sqlite3.connect(':memory:', check_same_thread=False), db_lock=threading.RLock(),
                         get_source_record=lambda s: source if s == 's' else None,
                         get_source_record_by_path=lambda p: source if p == str(path) else None)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    artifacts = ArtifactService(pm)
    extraction = SimpleNamespace(get_cached_block_snapshot=lambda s: {'blocks': blocks})
    service = DocumentLinkService(pm, artifacts, extraction)
    for name, kind, block, start in [('marker', 'note_reference', blocks[0], 15),
                                     ('note', 'document_note', blocks[1], 0)]:
        start = len(block.exact_text.rstrip()) - 1 if name == 'marker' else start
        artifacts.db.upsert_artifact(ArtifactRecord(
            artifact_id=name, source_id='s', source_path=str(path), source_type='pdf', artifact_type=kind,
            exact_text=block.exact_text[start:], locator={'page': block.page_num, 'block_id': block.block_id,
            'char_start': start, 'char_end': len(block.exact_text)}, metadata={'citation_style': 'footnote'}))
    artifacts.link_artifacts('marker', 'note', 'refers_to_note', created_by='citation_matcher')
    yield service
    pm._conn.close()


def test_exact_marker_geometry_preview_and_native_link(links):
    rows = links.page_links('s', [0])
    note = next(row for row in rows if row['kind'] == 'note')
    assert note['preview_text'].startswith('1. Literal <note>')
    assert note['target_page'] == 1 and note['target_artifact_id'] == 'note'
    assert all(rect[2]-rect[0] < 10 for rect in note['rects'])  # only the digit is clickable
    assert any(row['kind'] == 'xref' for row in rows)
    with pytest.raises(ValueError, match='eight'):
        links.page_links('s', range(9))


def test_stale_source_abstains_without_triggering_extraction(links):
    def stale(_):
        raise ValueError('source changed')
    links.extraction.get_cached_block_snapshot = stale
    assert all(row['kind'] == 'xref' for row in links.page_links('s', [0]))


def test_rejected_target_and_obsolete_assertions_do_not_navigate(links):
    edge = links.db.list_edges('marker')[0]
    for assertion in edge['assertions']:
        links.db.set_edge_assertion_review_state(assertion['assertion_id'], 'superseded')
    assert not any(row['kind'] == 'note' for row in links.page_links('s', [0]))


def test_legacy_reviewed_note_migrates_to_distinct_document_note(links):
    current = links.db.get_artifact('note')
    links.db.upsert_artifact(ArtifactRecord(
        artifact_id='legacy', source_id='s', artifact_type='citation_entry',
        exact_text=current['exact_text'], locator=current['locator'], review_state='verified',
        metadata={'citation_style': 'footnote'}))
    kept = ReviewMigration(links.artifacts).carry_forward(['legacy'], ['note'], citation_key)
    assert not kept
    assert links.db.get_artifact('note')['review_state'] == 'verified'
    assert links.db.resolve_current_artifact_id('legacy') == 'note'


def test_save_keeps_cursor_alive_during_iteration(tmp_path):
    from core.project_manager import ProjectManager
    connection = sqlite3.connect(tmp_path/'project.pdfproj', check_same_thread=False)
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('CREATE TABLE sample (value INTEGER)')
    connection.executemany('INSERT INTO sample VALUES (?)', [(i,) for i in range(100)])
    connection.commit()
    pm = SimpleNamespace(_conn=connection)
    cursor = connection.execute('SELECT value FROM sample ORDER BY value')
    assert cursor.fetchone() == (0,)
    worker = threading.Thread(target=ProjectManager._save_project_locked, args=(pm,))
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert cursor.fetchall() == [(i,) for i in range(1, 100)]
    assert connection.execute('SELECT count(*) FROM sample').fetchone()[0] == 100
    connection.close()


def test_a_reference_link_carries_its_doi_and_a_group_starts_with_the_first_number(links):
    db, marker, target = links.db, links.db.get_artifact('marker'), links.db.get_artifact('note')
    for number, doi in (('95', '10.1000/last'), ('93', ''), ('94', None)):
        db.upsert_artifact(ArtifactRecord(
            artifact_id='entry' + number, source_id='s', source_path=target['source_path'], source_type='pdf',
            artifact_type='citation_entry', exact_text=target['exact_text'], locator=target['locator'],
            metadata={'reference_number': number, 'doi': doi}))
    db.upsert_artifact(ArtifactRecord(
        artifact_id='cite', source_id='s', source_path=marker['source_path'], source_type='pdf',
        artifact_type='in_text_citation', exact_text='1', locator=marker['locator'], metadata={}))
    for number in ('95', '93', '94'):
        links.artifacts.link_artifacts('cite', 'entry' + number, 'cites', created_by='citation_matcher')
    found = [row for row in links.page_links('s', [0]) if row['kind'] == 'citation']
    assert [(row['label'], row['doi']) for row in found] == [
        ('Reference 93', ''), ('Reference 94', ''), ('Reference 95', '10.1000/last')]
