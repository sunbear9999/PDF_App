"""Atomic, source-scoped linked notes backed by real PDF geometry."""
import json
import sqlite3
import threading
import uuid
from types import SimpleNamespace
import fitz
import pytest
from core.db.annotation_db import AnnotationDB
from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.extraction.pdf_layout_parser import PDFLayoutParser
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.pdf_anchor_geometry import PdfAnchorGeometry
from core.services.intelligence.reference_note_service import ReferenceNoteService
from core.services.intelligence.source_anchor_resolver import SourceAnchorResolver


@pytest.fixture
def service(tmp_path):
    path=tmp_path/'paper.pdf'
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72,72),'In 2018 the city adopted ranked choice voting.')
        pdf.save(path)
    blocks=PDFLayoutParser().parse(str(path),'s')
    source={'id':'s','path':str(path),'source_type':'pdf','title':'paper.pdf','state':{}}
    pm=SimpleNamespace(_conn=sqlite3.connect(':memory:',check_same_thread=False),db_lock=threading.RLock(),
        list_sources=lambda **_:[source],get_source_record_by_path=lambda p:source if p==str(path) else None)
    pm._conn.execute('CREATE TABLE highlights (id TEXT PRIMARY KEY,doc_id,page_num,rect_coords,text_content,note_content,color)')
    pm.db_intelligence=IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    pm.db_annotations=AnnotationDB(pm)
    pm.query_highlights=pm.db_annotations.query_highlights
    pm.iter_highlights=pm.db_annotations.iter_highlights
    pm.get_highlight=pm.db_annotations.get_highlight
    pm.get_highlights=pm.db_annotations.get_highlights
    pm.upsert_highlight=pm.db_annotations.upsert_highlight
    pm.update_highlight_note=pm.db_annotations.update_highlight_note
    artifacts=ArtifactService(pm)
    extraction=SimpleNamespace(get_blocks=lambda doc_id:blocks)
    anchors=SourceAnchorResolver(pm,artifacts,extraction,PdfAnchorGeometry())
    block=blocks[0]
    artifacts.db.upsert_artifact(ArtifactRecord(artifact_id='passage',source_id='s',source_path=str(path),source_type='pdf',
        artifact_type='sentence',exact_text=block.exact_text,locator={'page':0,'block_id':block.block_id,'char_start':0,'char_end':len(block.exact_text)}))
    instance=ReferenceNoteService(pm,artifacts,anchors)
    instance.reference={'artifact_id':'passage','source_id':'s','quote':block.exact_text,'revision':1}
    yield instance
    pm._conn.close()


def save(service,body='My interpretation',origin=None,request_id=None,preview=None):
    preview=preview or service.prepare(service.reference)
    return service.save(service.reference,body,origin=origin,expected_project=preview['project_identity'],
        expected_token=preview['token'],request_id=request_id or str(uuid.uuid4()))


def test_linked_notes_use_scoped_keyset_pages_and_bulk_artifact_reads(service, monkeypatch):
    from core.services.content.linked_note_browsing import linked_notes
    pm = service.project_manager
    for index in range(66):
        save(service, body=f'Note {index}')
    pm.get_tags_for_node = lambda _: []
    calls = []
    pm.get_tags_for_doc = lambda path: calls.append(path) or []
    monkeypatch.setattr(pm, 'get_highlights', lambda: pytest.fail('Whole-project highlight scan'))
    reads = []
    original = service.db.get_artifacts_by_ids
    def read(identities):
        reads.append(len(identities))
        return original(identities)
    monkeypatch.setattr(service.db, 'get_artifacts_by_ids', read)
    path = pm.list_sources()[0]['path']
    notes = linked_notes(pm, [path], '')
    assert len(notes) == 66 and {row['content'] for row in notes} == {f'Note {index}' for index in range(66)}
    assert reads == [128, 4] and calls == [path]
    assert all(row['artifact_ref']['quote'] == service.reference['quote'] for row in notes)
    assert linked_notes(pm, [path], '', cancelled=lambda: True) == []


def test_save_is_atomic_and_retains_quote_anchor_note_and_source_bytes(service):
    pm=service.project_manager
    path=pm.list_sources()[0]['path']
    before=open(path,'rb').read()
    result=save(service)
    annotation=service.db.get_artifact(result['annotation_id'])
    note=service.db.get_artifact(result['note_id'])
    assert annotation['exact_text']==service.reference['quote'] and note['exact_text']=='My interpretation'
    assert note['metadata']['authored_by']=='user' and note['model_name']=='none'
    assert annotation['metadata']['artifact_ref']==service.reference|{'source_title':'','locator':{}}
    assert annotation['metadata']['saved_anchor']['spans'][0]['rects']
    assert service.anchors.resolve(result['annotation_id']).navigable
    assert len(pm.get_highlights())==1 and open(path,'rb').read()==before
    assert service.db.list_edges(result['note_id'])
    with pytest.raises(ValueError,match='saved source span'):
        service.artifacts.execute_review_command(result['annotation_id'],'repair',
            changes={'locator':{'page':2}},provenance_confirmed=True)
    service.artifacts.sync_annotation_artifact(result['highlight_id'])
    assert service.db.get_artifact(result['note_id'])['exact_text']=='My interpretation'


def test_request_retry_is_idempotent_and_cannot_overwrite_body(service):
    request=str(uuid.uuid4())
    first=save(service,request_id=request)
    second=save(service,request_id=request)
    assert second['reused'] and second['note_id']==first['note_id']
    assert len(service.project_manager.get_highlights())==1
    with pytest.raises(ValueError,match='already used'):
        save(service,'Different body',request_id=request)


def test_mid_transaction_failure_rolls_back_highlight_artifacts_and_edges(service,monkeypatch):
    before=service.db.knowledge_signature()
    monkeypatch.setattr(service.artifacts,'link_artifacts',lambda *args,**kwargs: (_ for _ in ()).throw(RuntimeError('injected')))
    with pytest.raises(RuntimeError,match='injected'):save(service)
    assert service.project_manager.get_highlights()=={}
    assert service.db.knowledge_signature()==before
    assert not service.db.list_artifacts(artifact_type='note')


def test_changed_revision_and_foreign_project_do_not_write(service):
    preview=service.prepare(service.reference)
    service.db.save_artifact_revision('passage',metadata={'tags':['new']})
    with pytest.raises(ValueError,match='changed'):save(service,preview=preview)
    preview=service.prepare(service.reference)
    preview['project_identity']=(0,0)
    with pytest.raises(ValueError,match='Project changed'):save(service,preview=preview)
    assert not service.project_manager.get_highlights()


@pytest.mark.parametrize('changes',[{'status':'stale'},{'review_state':'rejected'},{'metadata':{'migration_conflict':True}}])
def test_unsafe_artifact_is_not_saved(service,changes):
    service.db.save_artifact_revision('passage',field_changes=changes)
    with pytest.raises(ValueError):save(service)
    assert not service.project_manager.get_highlights()


def test_subquote_is_located_inside_named_artifact_and_fabricated_quote_is_blocked(service):
    service.reference['quote']='ranked choice voting'
    result=save(service)
    anchor=service.db.get_artifact(result['annotation_id'])['metadata']['saved_anchor']
    assert anchor['spans'][0]['quote']=='ranked choice voting'
    service.reference['quote']='invented quotation'
    with pytest.raises(ValueError,match='exact recorded span|not unique'):save(service)


def test_confirmed_migration_retains_old_quote_and_records_replacement(service):
    row=service.db.get_artifact('passage')
    service.db.upsert_artifact(ArtifactRecord(artifact_id='replacement',source_id='s',source_path=row['source_path'],source_type='pdf',
        artifact_type='sentence',exact_text=row['exact_text'],locator=row['locator']))
    service.db.record_artifact_alias('passage','replacement','migrated')
    service.db.mark_artifact_ids_status(['passage'],'superseded')
    result=save(service)
    meta=service.db.get_artifact(result['annotation_id'])['metadata']
    assert meta['artifact_ref']['artifact_id']=='passage' and meta['cited_artifact_id']=='replacement'
    service.reference['quote']='An invented historic quotation.'
    with pytest.raises(ValueError,match='original artifact'):save(service)


def test_saved_model_identity_comes_from_trace_and_edits_are_user_authored(service):
    service.project_manager.get_prompt_trace=lambda trace:{'calls':[{'model':'recorded-small-model','step_id':'answer'}]}
    origin={'kind':'assistant','trace_id':'trace','suggested_text':'AI comment'}
    result=save(service,'AI comment',origin)
    note=service.db.get_artifact(result['note_id'])
    assert note['model_name']=='recorded-small-model' and note['metadata']['authored_by']=='model'
    result=save(service,'My rewrite',origin)
    note=service.db.get_artifact(result['note_id'])
    assert note['model_name']=='none' and note['metadata']['authored_by']=='user'
    assert note['metadata']['assistant_lineage']['model_id']=='recorded-small-model'
    result=save(service,'Old suggestion',{'kind':'assistant'})
    assert service.db.get_artifact(result['note_id'])['model_name']=='unknown'


def test_note_edit_and_undo_keep_highlight_projection_in_sync(service):
    result=save(service)
    note=service.db.get_artifact(result['note_id'])
    change=service.artifacts.execute_review_command(note['artifact_id'],'save',changes={'exact_text':'Edited note'},expected_revision=note['revision'])
    assert service.project_manager.get_highlight(result['highlight_id'])['note_content']=='Edited note'
    service.artifacts.execute_review_command(note['artifact_id'],'undo',receipt=change['receipt'])
    assert service.project_manager.get_highlight(result['highlight_id'])['note_content']=='My interpretation'


def test_color_and_delete_are_guarded_and_delete_retires_retrievable_artifacts(service):
    result=save(service)
    row=service.db.get_artifact(result['annotation_id'])
    service.modify(row['artifact_id'],'color',expected_revision=row['revision'],expected_note_revision=1,expected_project=service.project_identity,color='#123abc')
    assert service.project_manager.get_highlight(result['highlight_id'])['color']=='#123abc'
    with pytest.raises(ValueError,match='changed'):
        service.modify(row['artifact_id'],'delete',expected_revision=row['revision'],expected_note_revision=1,expected_project=service.project_identity)
    current=service.db.get_artifact(row['artifact_id'])
    service.modify(row['artifact_id'],'delete',expected_revision=current['revision'],expected_note_revision=1,expected_project=service.project_identity)
    assert not service.project_manager.get_highlights()
    assert service.db.get_artifact(result['note_id'])['status']=='superseded'


def test_missing_file_and_changed_file_block_save_and_saved_overlay(service):
    preview=service.prepare(service.reference)
    path=service.project_manager.list_sources()[0]['path']
    result=save(service)
    assert service.overlays(path,[0])
    with open(path,'ab') as stream:stream.write(b'\n% changed source revision\n')
    with pytest.raises(ValueError,match='changed'):save(service,preview=preview)
    assert not service.overlays(path,[0])
    assert not service.anchors.resolve(result['annotation_id']).navigable
    import os
    os.remove(path)
    with pytest.raises(ValueError,match='missing'):save(service)


def test_content_revision_blocks_a_delete_started_before_edit(service):
    result=save(service)
    annotation=service.db.get_artifact(result['annotation_id'])
    service.artifacts.execute_review_command(result['note_id'],'save',changes={'exact_text':'Newer commentary'})
    with pytest.raises(ValueError,match='content changed'):
        service.modify(annotation['artifact_id'],'delete',expected_revision=annotation['revision'],
            expected_note_revision=1,expected_project=service.project_identity)
    assert service.project_manager.get_highlight(result['highlight_id'])['note_content']=='Newer commentary'


def test_notes_browsing_includes_project_notes_without_physical_pdf_annotations(service):
    from core.services.content.linked_note_browsing import linked_notes
    result=save(service)
    pm=service.project_manager
    pm.get_tags_for_node=lambda _:[]
    pm.get_tags_for_doc=lambda _:[]
    data=linked_notes(pm,[pm.list_sources()[0]['path']],None)
    assert len(data)==1 and data[0]['note_id']==result['note_id']
    assert data[0]['project_note'] and data[0]['content']=='My interpretation'
    assert data[0]['artifact_ref']['artifact_id']==result['annotation_id']
    assert linked_notes(pm,[pm.list_sources()[0]['path']],'unassigned tag')==[]


def test_media_segment_notes_retain_fractional_timestamps_and_independent_ids(service,tmp_path):
    audio=tmp_path/'voice.mp3'
    audio.write_bytes(b'example media fixture')
    service.project_manager.list_sources=lambda **_:[{'id':'media','path':str(audio),'source_type':'audio'}]
    service.db.upsert_artifact(ArtifactRecord(artifact_id='segment',source_id='media',source_type='audio',source_path=str(audio),
        artifact_type='transcript_segment',exact_text='Spoken observation.',locator={'start':12.25,'end':15.75}))
    service.reference={'artifact_id':'segment','quote':'Spoken observation.'}
    first,second=save(service),save(service)
    assert first['highlight_id']!=second['highlight_id']
    record=service.project_manager.get_highlight(first['highlight_id'])
    assert record['page_num']==12.25
    target=service.anchors.resolve(first['annotation_id'])
    assert target.spans[0].time_start==12.25 and target.spans[0].time_end==15.75
    assert service.db.get_artifact(first['note_id'])['locator']=={'start':12.25,'end':15.75}


def test_commentary_cannot_be_saved_as_a_source_quote(service):
    result=save(service)
    service.reference={'artifact_id':result['note_id'],'quote':'My interpretation'}
    with pytest.raises(ValueError,match='Commentary'):save(service)


def test_duplicate_phrase_in_block_never_moves_subquote_outside_named_artifact(service):
    block=service.anchors._des.get_blocks('s')[0]
    block.exact_text='ranked choice voting nearby. Then another sentence about ranked choice voting.'
    start=block.exact_text.index('Then')
    service.db.upsert_artifact(ArtifactRecord(artifact_id='later',source_id='s',source_path=service.reference.get('path'),source_type='txt',
        artifact_type='sentence',exact_text=block.exact_text[start:],locator={'block_id':block.block_id,'page':0,'char_start':start,'char_end':len(block.exact_text)}))
    source=service.project_manager.list_sources()[0]
    source['source_type']='txt'
    target=service.anchors.resolve_artifact_quote('later','ranked choice voting')
    assert target.spans[0].char_start==block.exact_text.rindex('ranked choice voting')


def test_saved_note_survives_database_reopen_without_hidden_commit(service,tmp_path):
    pm=service.project_manager
    pm._conn.commit()
    result=save(service)
    assert not pm._conn.in_transaction
    backup=sqlite3.connect(tmp_path/'reopen.sqlite',check_same_thread=False)
    pm._conn.backup(backup)
    pm._conn.close()
    pm._conn=backup
    assert pm.get_highlight(result['highlight_id'])['note_content']=='My interpretation'
    assert service.db.get_artifact(result['note_id'])['metadata']['artifact_ref']['artifact_id']=='passage'


def test_duplicate_filename_and_cross_source_request_reuse_cannot_overwrite_note(service,tmp_path):
    original_source=service.project_manager.list_sources()[0]
    other_dir=tmp_path/'other'
    other_dir.mkdir()
    other_path=other_dir/'paper.pdf'
    other_path.write_bytes(open(original_source['path'],'rb').read())
    other_source={**original_source,'id':'other','path':str(other_path)}
    service.project_manager.list_sources=lambda **_:[original_source,other_source]
    row=service.db.get_artifact('passage')
    service.db.upsert_artifact(ArtifactRecord(artifact_id='other-passage',source_id='other',source_type='pdf',source_path=str(other_path),
        artifact_type='sentence',exact_text=row['exact_text'],locator=row['locator']))
    request=str(uuid.uuid4())
    first=save(service,request_id=request)
    assert service.project_manager.get_highlight(first['highlight_id'])['doc_id']==original_source['path']
    service.reference={**service.reference,'artifact_id':'other-passage','source_id':'other'}
    with pytest.raises(ValueError,match='another note'):save(service,request_id=request)
    assert service.project_manager.get_highlight(first['highlight_id'])['doc_id']==original_source['path']
