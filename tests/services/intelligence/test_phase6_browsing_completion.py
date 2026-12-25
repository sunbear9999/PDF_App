"""Complete bounded traversal, ownership guards and serialized history reads."""
import json
import threading
from types import SimpleNamespace

import fitz
import pytest

from core.db.chat_queries import page as chat_page
from core.services.content.note_queries import query as note_page
from core.services.content.physical_note_browsing import physical_notes_page
from core.services.document.document_app_service import DocumentAppService
from core.services.content.notes_app_service import NotesAppService, NotesFetchWorker
from core.services.gui_bridge.workspace_annotation_service import WorkspaceAnnotationService
from core.events.domains.document_events import DocumentPayload
from core.events.domains.metadata_events import NotesPayload
from core.project_manager import ProjectManager
from .test_reference_notes import service, save


def tags(pm):
    pm.get_tags_for_doc = lambda _: []
    pm.get_tags_for_node = lambda _: []


def traverse(read, **kwargs):
    rows, cursor, seen = [], '', set()
    while True:
        page = read(cursor=cursor, **kwargs)
        rows.extend(page['items'])
        cursor = page['next_cursor']
        if not cursor:
            return rows
        assert cursor not in seen
        seen.add(cursor)
        assert len(seen) < 1000


def test_notes_page_traverses_every_saved_note_and_invalidates_on_new_edits(service):
    tags(service.project_manager)
    expected = {save(service, body=f'Note {i}')['highlight_id'] for i in range(73)}
    path = service.project_manager.list_sources()[0]['path']
    page = service.query_notes(source_path=path, limit=7)
    assert len(page['items']) <= 7 and page['next_cursor']
    rows = traverse(service.query_notes, source_path=path, limit=7)
    assert {row['annot_id'] for row in rows} == expected and len(rows) == len(expected)
    save(service, body='New note during browsing')
    with pytest.raises(ValueError, match='changed'):
        service.query_notes(source_path=path, limit=7, cursor=page['next_cursor'])
    with pytest.raises(ValueError, match='changed'):
        service.query_notes(source_path='/foreign.pdf', limit=7, cursor=page['next_cursor'])


def test_physical_and_project_notes_coexist_without_unbounded_reader_lists(service):
    pm = service.project_manager
    tags(pm)
    path = pm.list_sources()[0]['path']
    with fitz.open(path) as document:
        page = document[0]
        rect = fitz.Rect(page.get_text('words')[0][:4])
        for index in range(67):
            annotation = page.add_highlight_annot(rect)
            annotation.set_info(title=f'AINote|{index:03}', content=f'Legacy {index}')
            annotation.update()
        document.saveIncr()
    for index in range(8):
        save(service, body=f'Project {index}')
    pm.get_doc = lambda _: pytest.fail('Borrowed viewer handle')
    rows = traverse(service.query_notes, source_path=path, limit=9)
    assert len(rows) == 75 and len({row['annot_id'] for row in rows}) == 75
    assert all(row['legacy_authorship'] == 'unrecorded' and not row['is_ai'] for row in rows if not row.get('project_note'))
    position, observations = {}, []
    while position is not None:
        page = physical_notes_page(pm, path, position=position, limit=11)
        assert len(page['items']) <= 11
        observations.extend(page['items'])
        position = page['position']
    assert len(observations) == 67


def test_compatibility_notes_fetch_is_bounded_and_cancellable(service):
    pm = service.project_manager
    tags(pm)
    for index in range(31):
        save(service, body=f'Note {index}')
    worker = NotesFetchWorker(pm, 'Entire Project', '', None)
    rows = []
    worker.notes_ready.connect(rows.extend)
    worker.run()
    assert len(rows) == 25 and worker.snapshot['next_cursor']
    assert service.query_notes(cancelled=lambda: True)['cancelled']


def test_history_pages_include_every_revision_and_proposal_without_loading_all(service, monkeypatch):
    pm = service.project_manager
    result = save(service)
    for index in range(41):
        service.artifacts.execute_review_command(result['note_id'], 'save', changes={'exact_text': f'Review {index}'})
    for index in range(35):
        service.db._conn.execute('INSERT INTO intelligence_artifact_proposals '
            '(artifact_id,payload_hash,proposal_json,detected_at) VALUES (?,?,?,?)',
            (result['note_id'], f'hash{index:03}', json.dumps({'exact_text': f'Proposal {index}'}), '2026-10-16'))
    monkeypatch.setattr(service.db, 'list_artifact_revisions', lambda *_: pytest.fail('Unbounded revision query'))
    monkeypatch.setattr(service.db, 'list_artifact_proposals', lambda *_: pytest.fail('Capped compatibility proposal query'))
    rows = traverse(service.artifacts.query_artifact_history, artifact_id=result['note_id'], limit=8)
    assert len([row for row in rows if 'revision' in row]) == 41
    assert len([row for row in rows if 'revision' not in row]) == 35
    inspected = service.artifacts.inspect_artifact(result['note_id'], history=True)
    assert len(inspected['history_page']['items']) <= 25 and 'revisions' not in inspected


def test_chat_pages_preserve_payloads_and_traverse_more_than_one_page(service):
    pm = service.project_manager
    pm._conn.execute('CREATE TABLE chat_messages(id INTEGER PRIMARY KEY,tab_name,role,content,ui_format,trace_id,ui_payload)')
    payload = json.dumps([{'type':'citation_cards','items':[{'artifact_id':'passage','quote':'Saved quote'}]}])
    pm._conn.executemany('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',
        [(index,'chat','assistant' if index%2 else 'user',f'Message {index}','live_stream','trace',payload) for index in range(1,104)])
    rows = traverse(lambda **kwargs: chat_page(pm, 'chat', **kwargs))
    assert len(rows) == 103 and {row['id'] for row in rows} == set(range(1,104))
    assert all(row['ui_payload'] == payload and row['trace_id'] == 'trace' for row in rows)
    first = chat_page(pm, 'chat')
    assert [row['id'] for row in first['items']] == list(range(92,104))
    with pytest.raises(ValueError, match='changed'):
        chat_page(pm, 'other-tab', first['next_cursor'])


def test_cached_pdf_handles_reject_other_threads_and_metadata_reader_owns_its_handle(service):
    path = service.project_manager.list_sources()[0]['path']
    pm = ProjectManager()
    errors = []
    thread = threading.Thread(target=lambda: capture(errors, lambda: pm.get_doc(path)))
    thread.start()
    thread.join()
    assert len(errors) == 1 and isinstance(errors[0], RuntimeError)
    assert not pm.open_docs
    from core.citation_manager import CitationManager
    service.project_manager.get_doc = lambda _: pytest.fail('Shared handle')
    assert CitationManager(service.project_manager).extract_metadata(path)['doc_id'] == path


def capture(errors, operation):
    try:
        operation()
    except Exception as exc:
        errors.append(exc)


def test_unguarded_mutations_never_touch_source_or_remove_workspace_copies(service):
    path = service.project_manager.list_sources()[0]['path']
    before = open(path, 'rb').read()
    messages = []
    bus = SimpleNamespace(status_message_requested=SimpleNamespace(emit=lambda *args: messages.append(args[0])))
    adapter = SimpleNamespace(_reject_legacy_mutation=lambda: messages.append('Rejected'), bus=bus)
    for method in (DocumentAppService._update_highlight_note, DocumentAppService._update_highlight_color, DocumentAppService._delete_highlight):
        method(adapter, DocumentPayload(path=path, page_num=0, annot_id='UserNote|old'))
    NotesAppService._modify_note(SimpleNamespace(bus=bus), NotesPayload(pdf_path=path), 'delete')
    workspace = WorkspaceAnnotationService(SimpleNamespace(project_manager=service.project_manager), bus)
    assert workspace.delete_highlight_permanently('UserNote|old') is False
    assert open(path, 'rb').read() == before and len(messages) == 5


def test_derived_index_work_does_not_invalidate_semantic_collection_cursors(service):
    from core.db.browse_cursors import revision
    from core.db import highlight_queries
    tags(service.project_manager)
    for index in range(12): save(service, body=f'Note {index}')
    pm = service.project_manager
    path = pm.list_sources()[0]['path']
    page = service.query_notes(source_path=path, limit=4)
    original = revision(pm)
    # Rebuild an equivalent derived page index; only canonical writes invalidate cursors.
    pm._conn.execute('DELETE FROM highlight_pages')
    pm._conn.execute('INSERT OR IGNORE INTO highlight_pages ' + highlight_queries.PAGE_ROWS.format(owner='h', table='highlights h'))
    assert revision(pm) == original
    assert service.query_notes(source_path=path, limit=4, cursor=page['next_cursor'])['items']
    pm._conn.execute("UPDATE highlights SET note_content='Raw SQL writer' WHERE id=(SELECT id FROM highlights LIMIT 1)")
    with pytest.raises(ValueError, match='changed'):
        service.query_notes(source_path=path, limit=4, cursor=page['next_cursor'])


def test_browse_revision_setup_survives_an_outer_transaction_rollback(service):
    from core.db.browse_cursors import revision
    pm = service.project_manager
    pm._conn.execute('SAVEPOINT outer_test')
    assert revision(pm)
    pm._conn.execute('ROLLBACK TO outer_test')
    pm._conn.execute('RELEASE outer_test')
    assert revision(pm)


def test_chat_keeps_normal_turns_together_and_marks_oversized_continuations(service):
    pm = service.project_manager
    pm._conn.execute('CREATE TABLE chat_messages(id INTEGER PRIMARY KEY,tab_name,role,content,ui_format,trace_id,ui_payload)')
    continuation = json.dumps([{'type':'stream_chunk', 'chunk':'part', 'attach_to_previous':True}])
    rows = [(1,'chat','user','Question','text',None,None)]
    rows += [(i,'chat','assistant','part','text',None,continuation) for i in range(2,17)]
    rows += [(17,'chat','user','Next question','text',None,None), (18,'chat','assistant','Reply','text',None,None)]
    pm._conn.executemany('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)', rows)
    first = chat_page(pm, 'chat')
    assert [item['id'] for item in first['items']] == [17,18] and not first['continued']
    second = chat_page(pm, 'chat', first['next_cursor'])
    assert len(second['items']) == 12 and second['continued']
    third = chat_page(pm, 'chat', second['next_cursor'])
    assert [item['id'] for item in third['items']] == [1,2,3,4] and not third['next_cursor']


def test_note_edits_do_not_invalidate_saved_chat_pages(service):
    pm = service.project_manager
    pm._conn.execute('CREATE TABLE chat_messages(id INTEGER PRIMARY KEY,tab_name,role,content,ui_format,trace_id,ui_payload)')
    pm._conn.executemany('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',
        [(i,'chat','user',str(i),'text',None,None) for i in range(1,20)])
    first = chat_page(pm, 'chat')
    save(service, body='Unrelated note edit')
    assert chat_page(pm, 'chat', first['next_cursor'])['items']
    pm._conn.execute("UPDATE chat_messages SET content='Changed' WHERE id=1")
    with pytest.raises(ValueError, match='changed'):
        chat_page(pm, 'chat', first['next_cursor'])


def test_plugin_theme_registration_uses_the_gui_extension_registry():
    from core.plugins.extension_registry import PluginExtensionRegistry
    from core.plugins.papyrus_api import PapyrusAPI
    registry = PluginExtensionRegistry()
    api = SimpleNamespace(gui_extensions=registry, _plugin_id='example')
    PapyrusAPI.register_theme(api, 'Example', {'bg_main':'#123456'})
    assert [(spec.name, spec.theme_dict, spec.plugin_id) for spec in registry.get_themes()] == [
        ('Example', {'bg_main':'#123456'}, 'example')]
