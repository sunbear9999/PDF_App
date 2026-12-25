"""Batch parity, indexed reads and conservative migration handling."""
import json
import sqlite3
from types import SimpleNamespace

import pytest
from core.db.highlight_queries import ensure_indexes
from core.db.annotation_db import AnnotationDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.reference_hydration import MAX_MIGRATION_DEPTH
from core.project_manager import ProjectManager


@pytest.fixture
def pm(tmp_path):
    manager = ProjectManager()
    manager.project_filepath = str(tmp_path / 'batch.papyrus')
    manager.db_schema.init_database()
    yield manager
    manager._conn.close()


def publish(db, identity, **changes):
    data = dict(artifact_id=identity, source_id='s', source_type='pdf', artifact_type='sentence',
                exact_text='An original quote.', locator={'page': 2, 'char_start': 0, 'char_end': 18},
                metadata={'private': 'large payload'}, revision=3)
    data.update(changes)
    db.upsert_artifact(ArtifactRecord(**data))


def test_reference_batch_is_three_indexed_reads_and_preserves_distinct_snapshots(pm, monkeypatch):
    pm._conn.execute("INSERT INTO sources(id,path,title) VALUES ('s','/a/paper.pdf','paper.pdf')")
    service = ArtifactService(pm)
    refs = []
    for index in range(32):
        publish(service.db, str(index))
        refs.append({'artifact_id': str(index), 'quote': 'An original', 'revision': 1})
    monkeypatch.setattr(pm, 'list_sources', lambda **_: pytest.fail('No source-list scan allowed'))
    statements = []
    pm._conn.set_trace_callback(statements.append)
    results = service.resolve_references(refs, compact=True)
    pm._conn.set_trace_callback(None)
    assert len([sql for sql in statements if sql.startswith('SELECT')]) == 3
    assert len(results) == 32 and all(result['source_path'] == '/a/paper.pdf' for result in results)
    assert all('exact_text' not in result['row'] and 'metadata' not in result['row'] for result in results)
    assert all('reference' not in result for result in results)
    variants = service.resolve_references([{'artifact_id': '0', 'quote': 'An original', 'revision': 3},
                                         {'artifact_id': '0', 'quote': 'Different passage', 'revision': 1}])
    assert 'differs' not in variants[0]['summary'] and 'Changed since' not in variants[0]['summary']
    assert 'differs' in variants[1]['summary'] and 'Changed since' in variants[1]['summary']
    assert variants[1]['reference']['quote'] == 'Different passage'
    assert pm.get_source_record_by_path('/a/paper.pdf')['id'] == 's'


def test_batch_matches_single_read_for_aliases_scope_missing_and_legacy(pm):
    service = ArtifactService(pm)
    publish(service.db, 'old', status='superseded')
    publish(service.db, 'new', review_state='corrected')
    publish(service.db, 'conflict')
    service.db.record_artifact_alias('old', 'new', 'migrated')
    service.db.record_artifact_alias('conflict', None, 'needs_review')
    refs = [{'artifact_id': key, 'quote': 'Saved text'} for key in ('old', 'conflict', 'missing')]
    refs += [{'quote': 'Legacy'}, {'artifact_id': 'new', 'source_id': 'foreign'}]
    assert service.resolve_references(refs) == [service.resolve_reference(ref) for ref in refs]
    assert [row['state'] for row in service.resolve_references(refs)] == [
        'migrated', 'unresolved', 'missing', 'legacy', 'unresolved']
    with pytest.raises(ValueError, match='32'):
        service.resolve_references(refs * 7)


def test_alias_depth_is_bounded_and_missing_destination_is_distinct(pm):
    service = ArtifactService(pm)
    for index in range(MAX_MIGRATION_DEPTH + 1):
        publish(service.db, str(index))
        if index:
            service.db.record_artifact_alias(str(index - 1), str(index), 'migrated')
    result = service.resolve_reference({'artifact_id': '0'})
    assert result['state'] == 'unresolved' and 'limit' in result['summary']
    service.db.record_artifact_alias('0', 'missing', 'migrated')
    assert 'destination is missing' in service.resolve_reference({'artifact_id': '0'})['summary']


def highlight(identity, path='/a/paper.pdf', pages=(0, 4)):
    return {'id': identity, 'doc_id': path, 'page_num': pages[0],
            'rect_coords': json.dumps({'reference_anchor': {'spans': [{'page_index': page} for page in pages]}}),
            'text_content': 'Exact quote', 'note_content': 'Commentary', 'color': '#abcdef'}


def test_highlight_page_index_scopes_all_spans_and_survives_updates_rollback_delete(pm, monkeypatch):
    pm.upsert_highlight(highlight('LinkedNote|a'))
    pm.upsert_highlight(highlight('LinkedNote|b', '/b/paper.pdf'))
    monkeypatch.setattr(pm.db_annotations, 'get_highlights', lambda: pytest.fail('No whole-project scan'))
    assert pm.get_highlight('LinkedNote|a')['doc_id'] == '/a/paper.pdf'
    assert [row['id'] for row in pm.query_highlights('/a/paper.pdf', page_indices=[4, 0])] == ['LinkedNote|a']
    assert not pm.query_highlights('/a/paper.pdf', page_indices=[3])
    pm._conn.execute('SAVEPOINT edit_highlight')
    pm.upsert_highlight(highlight('LinkedNote|a', '/changed.pdf', (7,)), commit=False)
    assert not pm.query_highlights('/a/paper.pdf', page_indices=[0])
    assert pm.query_highlights('/changed.pdf', page_indices=[7])
    pm._conn.execute('ROLLBACK TO edit_highlight')
    pm._conn.execute('RELEASE edit_highlight')
    assert pm.query_highlights('/a/paper.pdf', page_indices=[4])
    pm.db_annotations.delete_highlight_record('LinkedNote|a')
    assert not pm._conn.execute("SELECT 1 FROM highlight_pages WHERE highlight_id='LinkedNote|a'").fetchone()
    plan = pm._conn.execute('EXPLAIN QUERY PLAN SELECT highlight_id FROM highlight_pages WHERE doc_id=? AND page_num=?',
                            ('/b/paper.pdf', 4)).fetchall()
    assert any('idx_highlight_pages_source_page' in str(row) for row in plan)


def test_highlight_keyset_pages_are_complete_scoped_and_cancelable(pm):
    for index in range(145):
        pm.upsert_highlight(highlight(f'LinkedNote|{index:03}'))
    pm.upsert_highlight(highlight('Unrelated', '/b/paper.pdf'))
    records = list(pm.iter_highlights('/a/paper.pdf', linked_only=True, limit=37))
    assert len(records) == 145 and len({row['id'] for row in records}) == 145
    assert not list(pm.iter_highlights('/a/paper.pdf', cancelled=lambda: True))
    assert not pm.query_highlights('/a/paper.pdf', page_indices=[])
    with pytest.raises(ValueError): pm.query_highlights('/a/paper.pdf', limit=129)
    with pytest.raises(ValueError): pm.query_highlights('/a/paper.pdf', page_indices=[True])


def test_existing_highlights_backfill_atomically_and_malformed_legacy_payloads_are_safe():
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE highlights(id TEXT PRIMARY KEY,doc_id,page_num,rect_coords,text_content,note_content,color)')
    db = AnnotationDB(SimpleNamespace(_conn=conn))
    db.upsert_highlight(highlight('LinkedNote|old'))
    ensure_indexes(conn)
    assert db.query_highlights('/a/paper.pdf', page_indices=[4])
    for index, data in enumerate(('not json', '[1,2]', '{"reference_anchor":{"spans":["bad",null,8]}}')):
        db.upsert_highlight(highlight(f'LinkedNote|bad{index}') | {'rect_coords': data})
    ensure_indexes(conn)
    assert len(db.query_highlights('/a/paper.pdf', page_indices=[4])) == 1
    conn.close()


def test_highlight_index_survives_schema_reopen(pm):
    pm.upsert_highlight(highlight('LinkedNote|existing'))
    previous = pm._conn
    pm.db_schema.init_database()
    assert pm._conn is not previous
    assert pm.query_highlights('/a/paper.pdf', page_indices=[4])[0]['id'] == 'LinkedNote|existing'


def test_highlight_index_is_lazy_and_checked_once_per_connection(pm, monkeypatch):
    from core.db import highlight_queries
    assert not pm._conn.execute("SELECT 1 FROM sqlite_master WHERE name='highlight_pages'").fetchone()
    pm.upsert_highlight(highlight('LinkedNote|before_read'))
    calls = []
    original = highlight_queries.ensure_indexes
    def ensure(conn):
        calls.append(1)
        return original(conn)
    monkeypatch.setattr(highlight_queries, 'ensure_indexes', ensure)
    assert pm.query_highlights('/a/paper.pdf', page_indices=[4])
    assert pm.query_highlights('/a/paper.pdf', page_indices=[0])
    assert calls == [1]
    pm.db_schema.init_database()
    assert pm.query_highlights('/a/paper.pdf', page_indices=[4])
    assert calls == [1, 1]


def test_first_highlight_read_inside_outer_rollback_does_not_cache_rolled_back_ddl(pm):
    pm.upsert_highlight(highlight('LinkedNote|before_transaction'))
    pm._conn.execute('SAVEPOINT caller_transaction')
    assert pm.query_highlights('/a/paper.pdf', page_indices=[4])
    pm._conn.execute('ROLLBACK TO caller_transaction')
    pm._conn.execute('RELEASE caller_transaction')
    assert not pm._conn.execute("SELECT 1 FROM sqlite_master WHERE name='highlight_pages'").fetchone()
    assert pm.query_highlights('/a/paper.pdf', page_indices=[4])
