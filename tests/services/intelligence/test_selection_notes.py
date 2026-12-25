"""Manual selection notes use real PDF words and pinned transcript windows."""
import copy
import uuid

import fitz
import pytest

from .test_reference_notes import service


def pdf_selection(service):
    source = service.project_manager.list_sources()[0]
    with fitz.open(source['path']) as doc:
        words = doc[0].get_text('words')
    return {'source_path': source['path'], 'source_id': source['id'], 'page_index': 0,
            'quote': ' '.join(word[4] for word in words), 'rects': [list(word[:4]) for word in words],
            'color': '#ffcc00'}


def save_selection(service, selection, *, preview=None, body='My note', request_id=None):
    preview = preview or service.prepare_selection(selection)
    return service.save({}, body, selection=selection, expected_token=preview['token'],
        expected_project=preview['project_identity'], request_id=request_id or str(uuid.uuid4()))


def test_manual_pdf_save_preserves_source_quote_provenance_color_and_canonical_navigation(service):
    selection = pdf_selection(service)
    before = open(selection['source_path'], 'rb').read()
    result = save_selection(service, selection)
    annotation, note = (service.db.get_artifact(result[key]) for key in ('annotation_id', 'note_id'))
    assert annotation['exact_text'] == selection['quote'] and note['exact_text'] == 'My note'
    assert annotation['metadata']['selection_provenance']['kind'] == 'manual_pdf_words'
    assert annotation['metadata']['artifact_ref']['artifact_id'] == ''
    assert annotation['model_name'] == note['model_name'] == 'none'
    assert note['metadata']['cited_artifact_ids'] == [annotation['artifact_id']]
    assert open(selection['source_path'], 'rb').read() == before
    assert service.project_manager.get_highlight(result['highlight_id'])['color'] == '#ffcc00'
    assert service.anchors.resolve(result['annotation_id']).navigable
    assert service.db.list_edges(result['annotation_id'])
    snapshot = service.note_snapshot(result['highlight_id'])
    assert snapshot['artifact_ref']['artifact_id'] == result['annotation_id']
    assert snapshot['note_revision'] == 1 and snapshot['content'] == 'My note'


@pytest.mark.parametrize('change', [
    {'quote': 'Fabricated text'}, {'quote': 2018}, {'page_index': True}, {'page_index': 3},
    {'source_id': 'foreign'}, {'color': 'yellow'}, {'artifact_id': 'passage'},
    {'rects': [[0, 0, 600, 800]]}, {'rects': [[float('nan'), 0, 12, 12]]},
])
def test_invalid_pdf_selection_abstains_without_writes(service, change):
    with pytest.raises(ValueError):
        service.prepare_selection(pdf_selection(service) | change)
    assert not service.project_manager.get_highlights()


def test_manual_save_revalidates_selection_project_and_is_idempotent(service):
    selection = pdf_selection(service)
    preview = service.prepare_selection(selection)
    with pytest.raises(ValueError, match='Project changed'):
        service.save({}, 'My note', selection=selection, expected_token=preview['token'],
            expected_project=(0, 0), request_id=str(uuid.uuid4()))
    request_id = str(uuid.uuid4())
    first = save_selection(service, selection, preview=preview, request_id=request_id)
    assert save_selection(service, selection, request_id=request_id)['reused']
    with pytest.raises(ValueError):
        save_selection(service, selection, body='Changed', request_id=request_id)
    changed = copy.deepcopy(selection)
    changed['rects'][0][0] += 2
    with pytest.raises(ValueError):
        save_selection(service, changed, preview=preview)
    assert service.note_snapshot(first['highlight_id'])['content'] == 'My note'


@pytest.mark.parametrize('indices', [[2, 1, 0], [0, 2, 3]])
def test_selection_cannot_reorder_or_silently_skip_pdf_words(service, indices):
    selection = pdf_selection(service)
    words = selection['quote'].split()
    selection['rects'] = [selection['rects'][i] for i in indices]
    selection['quote'] = ' '.join(words[i] for i in indices)
    with pytest.raises(ValueError, match='reading order'):
        service.prepare_selection(selection)


def test_manual_save_publication_failure_rolls_back_all_records(service, monkeypatch):
    selection = pdf_selection(service)
    before = service.db.knowledge_signature()
    def fail(*args, **kwargs):
        raise RuntimeError('Publication failed')
    monkeypatch.setattr(service.artifacts, 'link_artifacts', fail)
    with pytest.raises(RuntimeError):
        save_selection(service, selection)
    assert not service.project_manager.get_highlights()
    assert service.db.knowledge_signature() == before


@pytest.fixture
def media(service, tmp_path):
    source = {'id': 'media', 'path': str(tmp_path/'recording.wav'), 'source_type': 'audio', 'state': {}}
    with open(source['path'], 'wb') as stream:
        stream.write(b'media location fixture')
    sources = service.project_manager.list_sources() + [source]
    service.project_manager.list_sources = lambda **_: sources
    service.project_manager.get_source_record_by_path = lambda path: next((s for s in sources if s['path']==path), None)
    transcript = {'source_id': 'media', 'path': source['path'], 'status': 'completed', 'model': 'recorded-asr-model',
        'segments': [{'start': .125, 'end': 2.875, 'text': 'An opening statement.'},
                     {'start': 3.25, 'end': 6.75, 'text': 'A separate second statement.'}]}
    service.project_manager.get_video_transcript = lambda _: transcript
    selection = {'source_id': 'media', 'source_path': source['path'], 'quote': 'opening statement.', 'segment_indices': [0]}
    return selection, transcript


def test_transcript_note_keeps_fractional_segment_location_and_input_model(service, media):
    selection, _ = media
    first, second = (save_selection(service, selection) for _ in range(2))
    assert first['highlight_id'] != second['highlight_id']
    row = service.db.get_artifact(first['annotation_id'])
    assert row['locator'] == {'start': .125, 'end': 2.875}
    assert row['source_type'] == 'audio'
    assert row['metadata']['selection_provenance']['transcript_model'] == 'recorded-asr-model'
    assert row['model_name'] == 'none'  # Human selection; ASR identity belongs to its input provenance.
    assert service.anchors.resolve(row['artifact_id']).spans[0].time_start == .125


@pytest.mark.parametrize('change', [{'segment_indices': [1]}, {'segment_indices': [False]},
    {'segment_indices': [1, 0]}, {'segment_indices': [3]}, {'quote': 'Invented words'}])
def test_transcript_selection_does_not_search_neighboring_segments(service, media, change):
    selection, _ = media
    with pytest.raises(ValueError):
        service.prepare_selection(selection | change)


def test_changed_transcript_model_or_content_invalidates_open_draft(service, media):
    selection, transcript = media
    preview = service.prepare_selection(selection)
    transcript['model'] = 'different-asr-model'
    with pytest.raises(ValueError, match='changed'):
        save_selection(service, selection, preview=preview)
    assert not service.project_manager.get_highlights()


def test_linked_note_snapshot_after_delete_is_not_a_valid_action_target(service):
    result = save_selection(service, pdf_selection(service))
    data = service.note_snapshot(result['highlight_id'])
    service.modify(data['annotation_id'], 'delete', expected_revision=data['revision'],
                   expected_note_revision=data['note_revision'], expected_project=data['project_identity'])
    with pytest.raises(ValueError):
        service.note_snapshot(result['highlight_id'])
