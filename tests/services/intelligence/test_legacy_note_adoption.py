"""On-disk annotations are explicit source-preserving, idempotent imports."""
import uuid

import fitz
import pytest

from core.services.content.physical_note_browsing import physical_notes
from .test_reference_notes import service
from .test_selection_notes import save_selection


@pytest.fixture
def legacy(service):
    pm = service.project_manager
    path = pm.list_sources()[0]['path']
    with fitz.open(path) as document:
        page = document[0]
        annotation = page.add_highlight_annot([fitz.Rect(word[:4]) for word in page.get_text('words')])
        annotation.set_info(title='AINote|historical', subject='Old display label', content='Original untraced commentary')
        annotation.update()
        document.saveIncr()
    pm.get_tags_for_doc = lambda _: []
    pm.get_tags_for_node = lambda _: []
    pm.get_doc = lambda _: pytest.fail('Borrowed mutable GUI document')
    return physical_notes(pm, path, '')[0]


def test_explicit_adoption_keeps_file_and_original_unknown_authorship_and_reuses_identity(service, legacy):
    path = legacy['pdf_path']
    before = open(path, 'rb').read()
    selection = legacy['legacy_selection']
    first = save_selection(service, selection, body=legacy['content'])
    note = service.db.get_artifact(first['note_id'])
    assert note['metadata']['authored_by'] == 'unknown'
    assert note['metadata']['legacy_authorship'] == 'unrecorded'
    assert note['extractor_name'] == 'legacy_annotation_import' and note['model_name'] == 'none'
    assert not legacy['is_ai']  # A historical title is not an authorship trace.
    assert note['metadata']['selection_provenance']['original_annotation']['info']['title'] == 'AINote|historical'
    assert open(path, 'rb').read() == before
    # Human edits after adoption must survive another import and request ID.
    service.artifacts.execute_review_command(first['note_id'], 'save', changes={'exact_text': 'Reviewed canonical commentary'})
    second = save_selection(service, selection, body=legacy['content'], request_id=str(uuid.uuid4()))
    assert second['reused'] and second['note_id'] == first['note_id']
    assert service.note_snapshot(first['highlight_id'])['content'] == 'Reviewed canonical commentary'
    with pytest.raises(ValueError, match='already used'):
        save_selection(service, selection, body='Would overwrite reviewed note')
    assert len(service.project_manager.get_highlights()) == 1
    assert service.anchors.resolve(first['annotation_id']).navigable


def test_adoption_revision_check_rejects_changed_physical_annotation(service, legacy):
    preview = service.prepare_selection(legacy['legacy_selection'])
    descriptor = legacy['legacy_selection']['legacy_annotation']
    with fitz.open(legacy['pdf_path']) as document:
        page = document[descriptor['page_index']]
        annotation = page.load_annot(descriptor['xref'])
        annotation.set_info(content='Changed after preview')
        annotation.update()
        document.saveIncr()
    with pytest.raises(ValueError, match='changed'):
        save_selection(service, legacy['legacy_selection'], preview=preview)
    assert not service.project_manager.get_highlights()


def test_edited_import_is_human_commentary_with_unknown_original_retained(service, legacy):
    result = save_selection(service, legacy['legacy_selection'], body='My corrected commentary')
    note = service.db.get_artifact(result['note_id'])
    assert note['metadata']['authored_by'] == 'user' and note['model_name'] == 'none'
    assert note['metadata']['legacy_original_content'] == legacy['content']


def test_notes_worker_owns_pdf_reader_and_skips_nonpdf_physical_reads(service, legacy):
    from core.services.content.notes_app_service import NotesFetchWorker
    pm = service.project_manager
    path = legacy['pdf_path']
    original = pm.list_sources
    pm.list_sources = lambda **kwargs: original(**kwargs) + [{'id':'txt','path':'not-a-pdf.txt','source_type':'txt'}]
    pm.get_source_type = lambda value: 'pdf' if value == path else 'txt'
    records, errors = [], []
    worker = NotesFetchWorker(pm, 'Whole Project', '', None)
    worker.notes_ready.connect(records.extend)
    worker.notes_failed.connect(errors.append)
    worker.run()
    assert not errors and len(records) == 1 and records[0]['legacy_selection']


def test_unreadable_physical_source_does_not_discard_other_note_sources(service, legacy, tmp_path):
    assert physical_notes(service.project_manager, str(tmp_path/'missing.pdf'), '') == []
    bad = tmp_path/'bad.pdf'
    bad.write_text('not a PDF')
    assert physical_notes(service.project_manager, str(bad), '') == []
    assert physical_notes(service.project_manager, legacy['pdf_path'], '')


def test_callers_cannot_forge_derived_import_lineage_or_stable_identity(service):
    from .test_selection_notes import pdf_selection
    selection = pdf_selection(service)
    selection['legacy_snapshot'] = {'info':{'content':'My note'},'request_id':str(uuid.uuid4())}
    result = save_selection(service, selection, body='My note')
    note = service.db.get_artifact(result['note_id'])
    assert note['metadata']['authored_by'] == 'user' and 'legacy_authorship' not in note['metadata']
