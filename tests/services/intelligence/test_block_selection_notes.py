"""Real text/image inputs: source-bound blocks, raw coordinates and reopen guards."""
from dataclasses import asdict
import copy
from types import SimpleNamespace

import pytest
from PIL import Image

from core.db.extraction_db import ExtractionDB
from core.services.extraction.document_extraction_service import DocumentExtractionService
from core.services.extraction.extraction_cache import ExtractionCache
from core.services.extraction.formats.plaintext_parser import PlainTextParser
from core.services.extraction.formats.image_ocr_parser import ImageOcrParser
from .test_reference_notes import service
from .test_selection_notes import save_selection


@pytest.fixture
def block_source(service, tmp_path):
    pm = service.project_manager
    path = str(tmp_path / 'notes.txt')
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write('Repeated 😀 <b>literal</b> text.\n\nRepeated 😀 <b>literal</b> text.\n\nLast paragraph.')
    source = {'id': 'text', 'path': path, 'source_type': 'txt', 'state': {}}
    original = pm.get_source_record_by_path
    pm.get_source_record_by_path = lambda value: source if value == path else original(value)
    pm.get_source_record = lambda value: source if value == source['id'] else None
    pm.db_extraction = ExtractionDB(pm)
    pm.db_extraction.init_tables()
    cache = ExtractionCache(pm)
    extraction = DocumentExtractionService(pm, SimpleNamespace(extraction_action_requested=SimpleNamespace(connect=lambda *_: None), extraction_state_changed=SimpleNamespace(emit=lambda *_: None)), cache)
    rows = [extraction._block_to_dict(block) for block in PlainTextParser().parse(path, path)]
    extraction.import_blocks(path, rows)
    service.artifacts.document_extraction_service = extraction
    service.anchors._des = extraction
    snapshot = service.selection_source_snapshot(path)
    block = snapshot['blocks'][1]
    selection = {key: snapshot[key] for key in ('source_path', 'source_id', 'source_hash', 'blocks_hash')}
    selection.update(quote=block.exact_text, block_spans=[{'block_id': block.block_id,
        'char_start': 0, 'char_end': len(block.exact_text)}])
    return source, selection, extraction


def test_repeated_text_uses_named_occurrence_and_keeps_input_producer_after_cache_reopen(service, block_source):
    source, selection, extraction = block_source
    before = open(source['path'], 'rb').read()
    result = save_selection(service, selection)
    annotation = service.db.get_artifact(result['annotation_id'])
    span = annotation['metadata']['saved_anchor']['spans'][0]
    assert span['block_id'].endswith('_b1') and span['quote'] == selection['quote']
    assert annotation['metadata']['selection_provenance']['input_producers'][span['block_id']]['extractor_name'] == 'plaintext_parser'
    assert annotation['model_name'] == 'none'
    extraction._cache = ExtractionCache(service.project_manager)
    reopened = service.selection_source_snapshot(source['path'])
    assert reopened['blocks_hash'] == selection['blocks_hash']
    assert reopened['blocks'][1].provenance.extractor_name == 'plaintext_parser'
    assert service.anchors.resolve(result['annotation_id']).navigable
    assert open(source['path'], 'rb').read() == before


@pytest.mark.parametrize('change', ['quote', 'surrogate_offset', 'source_hash', 'blocks_hash', 'unknown_block', 'bool_offset'])
def test_invalid_block_selection_never_writes(service, block_source, change):
    _, selection, _ = block_source
    selection = copy.deepcopy(selection)
    if change == 'quote': selection['quote'] = 'Invented quote'
    elif change == 'surrogate_offset': selection['block_spans'][0]['char_end'] += 1
    elif change in {'source_hash', 'blocks_hash'}: selection[change] = 'stale'
    elif change == 'unknown_block': selection['block_spans'][0]['block_id'] = 'missing'
    else: selection['block_spans'][0]['char_start'] = False
    with pytest.raises(ValueError):
        service.prepare_selection(selection)
    assert not service.project_manager.get_highlights()


def test_source_or_extraction_changes_invalidate_preview_without_implicit_parsing(service, block_source, monkeypatch):
    source, selection, extraction = block_source
    preview = service.prepare_selection(selection)
    monkeypatch.setattr(extraction, 'get_blocks', lambda *_: pytest.fail('Implicit parsing'))
    rows = [asdict(block) for block in extraction.get_cached_block_snapshot(source['path'])['blocks']]
    rows[1]['exact_text'] = 'Changed extraction'
    extraction.import_blocks(source['path'], rows)
    with pytest.raises(ValueError, match='changed'):
        save_selection(service, selection, preview=preview)
    assert not service.project_manager.get_highlights()


def test_changed_source_is_not_navigable_and_cannot_be_resaved(service, block_source):
    source, selection, _ = block_source
    result = save_selection(service, selection)
    with open(source['path'], 'a') as stream: stream.write('Changed bytes')
    assert not service.anchors.resolve(result['annotation_id']).navigable
    with pytest.raises(ValueError, match='changed'):
        service.prepare_selection(selection)


def test_multiblock_range_cannot_skip_intervening_text(service, block_source):
    source, selection, extraction = block_source
    blocks = extraction.get_cached_block_snapshot(source['path'])['blocks']
    chosen = [blocks[0], blocks[2]]
    selection.update(quote='\n'.join(block.exact_text for block in chosen), block_spans=[
        {'block_id': block.block_id, 'char_start': 0, 'char_end': len(block.exact_text)} for block in chosen])
    with pytest.raises(ValueError, match='consecutive'):
        service.prepare_selection(selection)
    chosen = blocks[:2]
    selection.update(quote='\n'.join(block.exact_text for block in chosen), block_spans=[
        {'block_id': block.block_id, 'char_start': 0, 'char_end': len(block.exact_text)} for block in chosen])
    result = save_selection(service, selection)
    assert len(service.anchors.resolve(result['annotation_id']).spans) == 2


@pytest.fixture
def image_source(service, block_source, tmp_path):
    source, selection, extraction = block_source
    source.update(path=str(tmp_path/'image.png'), source_type='image')
    Image.new('RGB', (200,100), 'white').save(source['path'])
    data = {'text': ['Repeated', 'text'], 'conf': [95, 95], 'block_num': [1,1], 'par_num': [1,1],
            'line_num': [1,1], 'left': [5,85], 'top': [10,10], 'width': [70,40], 'height': [15,15]}
    blocks = ImageOcrParser._blocks_from_ocr_data(data, source['path'])
    # Simulated OCR output, real image geometry: no Tesseract/model accuracy claim.
    service.project_manager.get_source_record_by_path = lambda value: source if value == source['path'] else None
    extraction.import_blocks(source['path'], [extraction._block_to_dict(block) for block in blocks])
    snapshot = service.selection_source_snapshot(source['path'])
    selection = {key: snapshot[key] for key in ('source_id','source_path','source_hash','blocks_hash')}
    selection.update(quote=blocks[0].exact_text, block_spans=[{'block_id': blocks[0].block_id, 'char_start':0,'char_end':len(blocks[0].exact_text)}])
    return source, selection, extraction


def test_real_image_input_uses_ocr_block_pixels_without_claiming_word_precision(service, image_source):
    source, selection, extraction = image_source
    result = save_selection(service, selection)
    target = service.anchors.resolve(result['annotation_id'])
    assert target.coordinate_basis == 'image_pixels' and target.spans[0].rects == ((5.,10.,125.,25.),)
    assert 'not individual' in target.reason
    rows = [asdict(block) for block in extraction.get_cached_block_snapshot(source['path'])['blocks']]
    rows[0]['bbox'] = [0,0,500,500]
    extraction.import_blocks(source['path'], rows)
    snapshot = service.selection_source_snapshot(source['path'])
    selection['blocks_hash'] = snapshot['blocks_hash']
    with pytest.raises(ValueError, match='outside'):
        service.prepare_selection(selection)


def test_explicit_processing_upgrades_old_unbound_cache_without_implicit_model_work(service, block_source):
    source, selection, extraction = block_source
    extraction._cache._store.invalidate_extractor(source['path'], 'block_source_snapshot', 'snapshot')
    extraction._cache = ExtractionCache(service.project_manager)
    with pytest.raises(ValueError, match='snapshot'):
        extraction.get_cached_block_snapshot(source['path'])
    extraction.set_layout_parser(PlainTextParser())
    blocks = extraction.refresh_blocks(source['path'])
    assert blocks and extraction.get_cached_block_snapshot(source['path'])['source_hash'] == selection['source_hash']
    assert service.prepare_selection(selection)['anchor']['navigable']


def test_saved_block_namespace_can_be_selected_explicitly_when_id_and_path_caches_coexist(service, block_source):
    source, selection, extraction = block_source
    other_rows = [extraction._block_to_dict(block) for block in PlainTextParser().parse(source['path'], source['id'])]
    extraction.import_blocks(source['id'], other_rows)
    current = service.selection_source_snapshot(source['path'])
    assert current['blocks'][0].block_id.startswith(source['id'])
    chosen_ids = [item['block_id'] for item in selection['block_spans']]
    recorded = service.selection_source_snapshot(source['path'], chosen_ids)
    assert recorded['blocks_hash'] == selection['blocks_hash']
    assert service.prepare_selection(selection)['anchor']['navigable']
