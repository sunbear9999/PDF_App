"""Service commands behind the small note box: body edits, undoable delete, one-call save, hit rows."""
import uuid

import pytest

from .test_reference_notes import service
from .test_selection_notes import pdf_selection


def _new(service, body=''):
    result = service.save_selection(pdf_selection(service), body, expected_project=service.project_identity,
                                    request_id=str(uuid.uuid4()))
    return result, service.note_snapshot(result['highlight_id'])


def _modify(service, snap, command, **kwargs):
    return service.modify(snap['annotation_id'], command, expected_revision=snap['revision'],
                          expected_note_revision=snap['note_revision'],
                          expected_project=snap['project_identity'], **kwargs)


def test_save_selection_with_empty_body_creates_exactly_one_highlight(service):
    result, snap = _new(service)
    assert snap['content'] == '' and snap['color'] == '#ffcc00'
    assert len(list(service.project_manager.iter_highlights(pdf_selection(service)['source_path'], linked_only=True))) == 1
    assert result['highlight_id'] == snap['highlight_id']


def test_body_command_updates_note_and_bumps_only_the_note_revision(service):
    _, snap = _new(service)
    _modify(service, snap, 'body', body='Typed later')
    after = service.note_snapshot(snap['highlight_id'])
    assert after['content'] == 'Typed later'
    assert after['note_revision'] == snap['note_revision'] + 1 and after['revision'] == snap['revision']
    assert service.project_manager.get_highlight(snap['highlight_id'])['note_content'] == 'Typed later'


def test_stale_note_revision_is_refused(service):
    _, snap = _new(service)
    _modify(service, snap, 'body', body='first')
    with pytest.raises(ValueError):
        _modify(service, snap, 'body', body='stale overwrite')
    assert service.note_snapshot(snap['highlight_id'])['content'] == 'first'


def test_color_command_bumps_annotation_revision(service):
    _, snap = _new(service)
    _modify(service, snap, 'color', color='#00aaff')
    after = service.note_snapshot(snap['highlight_id'])
    assert after['color'] == '#00aaff' and after['revision'] == snap['revision'] + 1


def test_delete_then_restore_brings_back_highlight_and_note(service):
    _, snap = _new(service, 'keep me')
    record = _modify(service, snap, 'delete')['restore']
    assert service.project_manager.get_highlight(snap['highlight_id']) is None
    with pytest.raises(ValueError):
        service.note_snapshot(snap['highlight_id'])
    service.restore(record, expected_project=service.project_identity)
    back = service.note_snapshot(snap['highlight_id'])
    assert back['content'] == 'keep me' and back['color'] == '#ffcc00'
    with pytest.raises(ValueError):
        service.restore(record, expected_project=service.project_identity)


def test_overlay_rows_carry_highlight_id_preview_and_hits(service):
    _, snap = _new(service, 'x' * 500)
    path = pdf_selection(service)['source_path']
    rows = service.overlays(path, [0])
    assert rows and rows[0]['highlight_id'] == snap['highlight_id'] and len(rows[0]['preview']) == 240
    image = service.overlay_images(path, [0])[0]
    assert image['hits'][0]['highlight_id'] == snap['highlight_id'] and image['hits'][0]['rects']
