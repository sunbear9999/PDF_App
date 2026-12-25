"""Paged Inbox retains canonical notes/entities and legacy saved discoveries."""
import fitz
import pytest
from core.db.graph_db import GraphDB
from core.models.ontology_model import EntityModel
from core.models.intelligence_models import ArtifactRecord
from .test_reference_notes import service, save


def setup(service):
    pm=service.project_manager
    pm.get_tags_for_doc=lambda _:[]; pm.get_tags_for_node=lambda _:[]
    pm._conn.execute('CREATE TABLE entities (id TEXT PRIMARY KEY,entity_type,origin_id,properties,state)')
    graph=GraphDB(pm)
    pm.query_saved_discoveries=graph.query_saved_discoveries; pm.get_entity=graph.get_entity
    return graph


def collect(service,**kwargs):
    output=[]; cursor=''; seen=set()
    while True:
        page=service.query_workspace_inbox(cursor=cursor,**kwargs)
        output.extend(page['items']); cursor=page['next_cursor']
        if not cursor: return output
        assert cursor not in seen; seen.add(cursor)
        assert len(seen)<200


def test_inbox_notes_are_bounded_exclude_canvas_ids_and_preserve_canonical_content(service,monkeypatch):
    setup(service)
    notes=[save(service,body=f'Note {index}') for index in range(31)]
    monkeypatch.setattr(service.project_manager,'get_highlights',lambda:pytest.fail('Whole-project scan'))
    first=service.query_workspace_inbox()
    assert len(first['items'])==25 and first['next_cursor']
    rows=collect(service,excluded_ids=[notes[0]['highlight_id']],limit=7)
    assert len(rows)==30 and all(row['inbox_id']!=notes[0]['highlight_id'] for row in rows)
    prepared=service.prepare_workspace_import(first['items'][:2],expected_project=first['project_identity'],expected_revision=first['selection_revision'])
    assert all(row['kind']=='annotation' for row in prepared['items'])
    assert service.db.get_artifact(notes[0]['note_id'])['exact_text']=='Note 0'


def test_inbox_saved_discoveries_keep_legacy_type_and_properties_and_skip_sources(service):
    graph=setup(service)
    for index in range(32):
        graph.upsert_entity(EntityModel(id=f'd{index:02}',entity_type='entity.concept',properties={'name':f'Concept {index}','context':'Original'},state={'origin':'deterministic'}))
    graph.upsert_entity(EntityModel(id='bare',entity_type='entity.source',properties={'path':'file.pdf','title':'File'},state={'origin':'deterministic'}))
    graph.upsert_entity(EntityModel(id='quote',entity_type='entity.quote',properties={'text':'Quote'},state={'origin':'deterministic'}))
    graph.upsert_entity(EntityModel(id='not_saved',properties={'text':'AI output'},state={'origin':'ai'}))
    rows=collect(service,kind='discoveries',limit=5)
    assert len(rows)==32 and rows[0]['entity']['properties']['context']=='Original'
    page=service.query_workspace_inbox(kind='discoveries')
    result=service.prepare_workspace_import(page['items'][:1],expected_project=page['project_identity'],expected_revision=page['selection_revision'])
    assert result['items'][0]['data']['type']=='entity.concept'
    graph.upsert_entity(EntityModel(id='d00',properties={'text':'Changed'},state={'origin':'deterministic'}))
    with pytest.raises(ValueError,match='project changed'):
        service.prepare_workspace_import(page['items'][:1],expected_project=page['project_identity'],expected_revision=page['selection_revision'])


def test_inbox_canonical_entities_have_independent_reference_copies(service):
    setup(service)
    service.db.upsert_artifact(ArtifactRecord(artifact_id='alice',artifact_type='entity',exact_text='Alice',metadata={'entity_type':'PERSON'}))
    service.db.upsert_artifact(ArtifactRecord(artifact_id='mention',source_id='s',artifact_type='entity_mention',exact_text='Alice',parent_artifact_id='alice'))
    page=service.query_workspace_inbox(kind='entities')
    result=service.prepare_workspace_import(page['items'],expected_project=page['project_identity'],expected_revision=page['selection_revision'])
    entity=result['items'][0]['data']
    assert entity['type']=='entity.person_org' and entity['artifact_ref']['artifact_id']=='alice'
    entity['text']='Canvas edit'
    assert service.db.get_artifact('alice')['exact_text']=='Alice'


def test_inbox_physical_observations_recheck_fingerprint_before_copying(service):
    setup(service)
    file=service.project_manager.list_sources()[0]['path']
    with fitz.open(file) as pdf:
        page0=pdf[0]
        annotation=page0.add_highlight_annot(page0.search_for('2018'))
        annotation.set_info(title='UserNote|legacy',subject='2018',content='Original note'); annotation.update()
        pdf.saveIncr()
    rows=collect(service)
    item=next(row for row in rows if row['inbox_id']=='UserNote|legacy')
    assert item['legacy_authorship']=='unrecorded'
    page=service.query_workspace_inbox()
    result=service.prepare_workspace_import([item],expected_project=page['project_identity'],expected_revision=page['selection_revision'])
    assert result['items'][0]['data']['content']=='Original note'
    with fitz.open(file) as pdf:
        page0=pdf[0]; annotation=next(page0.annots()); annotation.set_info(content='Changed'); annotation.update(); pdf.saveIncr()
    with pytest.raises(ValueError):
        service.prepare_workspace_import([item],expected_project=page['project_identity'],expected_revision=page['selection_revision'])


def test_inbox_cancellation_and_project_guards(service):
    setup(service); save(service)
    assert service.query_workspace_inbox(cancelled=lambda:True)['cancelled']
    page=service.query_workspace_inbox()
    with pytest.raises(ValueError,match='project changed'):
        service.prepare_workspace_import(page['items'],expected_project=[0,0],expected_revision=page['selection_revision'])


def test_db_only_legacy_pdf_notes_remain_explicit_import_observations(service):
    setup(service)
    pm=service.project_manager; source=pm.list_sources()[0]
    pm.upsert_highlight({'id':'UserNote|stored-only','doc_id':source['path'],'page_num':0,
        'text_content':'Saved snapshot','note_content':'Commentary from older version','rect_coords':'[]','color':'#aabbcc'})
    page=service.query_workspace_inbox(kind='legacy_notes')
    assert page['items'][0]['legacy_authorship']=='unrecorded'
    imported=service.prepare_workspace_import(page['items'],expected_project=page['project_identity'],expected_revision=page['selection_revision'])
    assert imported['items'][0]['data']['content']=='Commentary from older version'
    assert imported['items'][0]['data']['source_id']=='s'


def test_inbox_pages_stay_full_when_many_notes_are_already_on_the_board(service):
    setup(service)
    notes=[save(service,body=f'Note {index}') for index in range(31)]
    placed=[note['highlight_id'] for note in notes[:10]]
    first=service.query_workspace_inbox(excluded_ids=placed,limit=7)
    assert len(first['items'])==7 and first['next_cursor']
    rows=collect(service,excluded_ids=placed,limit=7)
    assert len(rows)==21 and not {row['inbox_id'] for row in rows}&set(placed)
    assert len({row['inbox_id'] for row in rows})==21


def test_inbox_count_reports_remaining_and_already_added(service):
    setup(service)
    notes=[save(service,body=f'Note {index}') for index in range(12)]
    pm=service.project_manager
    pm.upsert_highlight({'id':'legacy-1','doc_id':pm.list_sources()[0]['path'],'page_num':0,'rect_coords':'{}',
                         'text_content':'old','note_content':'','color':'#ff0'})
    counted=service.count_workspace_inbox(kind='notes',excluded_ids=[notes[0]['highlight_id'],'unrelated'])
    assert counted['remaining']==11 and counted['already_added']==1
    assert counted['exact'] is False  # PDF sources may hold annotations not read yet
    legacy=service.count_workspace_inbox(kind='legacy_notes',excluded_ids=[])
    assert legacy['remaining']==13 and legacy['exact'] is True


def test_inbox_short_inner_read_continues_with_a_smaller_remainder(service, monkeypatch):
    """Regression: the outer Inbox asks the notes query again for the rest of a page; the
    inner cursor used to embed the page size, so the second read failed with
    "The collection changed" and later notes never appeared."""
    import core.services.content.note_queries as note_queries
    setup(service)
    notes = [save(service, body=f'Note {index}') for index in range(12)]
    monkeypatch.setattr(note_queries, 'SCAN_BATCHES', 1)       # one read per inner call
    placed = [note['highlight_id'] for note in notes[:10]]      # only 2 left, after 10 on the board
    page = service.query_workspace_inbox(excluded_ids=placed, limit=7)
    assert {row['inbox_id'] for row in page['items']} == {note['highlight_id'] for note in notes[10:]}
    assert page['exhausted']
    first = service.query_notes(limit=5)
    assert service.query_notes(cursor=first['next_cursor'], limit=3)['items']   # a different size is fine
