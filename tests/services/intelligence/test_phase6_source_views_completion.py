"""Bounded source pages, dense overlays and real AI Setup worker discovery."""
import copy
import threading
from types import SimpleNamespace

import fitz
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene, QGraphicsRectItem

from core.events.event_bus import EventBus
from core.models.intelligence_models import ArtifactRecord
from core.registries.llm_backend_registry import LLMBackendRegistry, BackendSpec, ModelInfo
from core.services.intelligence.model_readiness_service import ModelReadinessService
from gui.components.artifact_reference import ArtifactReferenceWidget
from gui.components.reflowable_text_viewer import ReflowableTextViewer
from gui.components.project_highlight_layer import ProjectHighlightLayer
from gui.components.dialogs.ai_setup_tab import AISetupSettingsTab as AISetupTab
from .test_reference_notes import service
from .test_reference_notes_gui import ctx, APP, wait_for
from .test_block_selection_notes import block_source
from .test_phase6_browsing_gui_completion import close_widget, drain


def test_large_raw_block_pages_keep_exact_ranges_across_display_chunks(ctx, service, block_source, monkeypatch):
    source, _, extraction = block_source
    raw = ('😀 Literal <b>source</b> text with CRLF\r\n' * 4000)
    with open(source['path'], 'w', encoding='utf-8', newline='') as stream:
        stream.write(raw)
    block = extraction._block_to_dict(extraction.get_blocks(source['path'])[0])
    block['exact_text'], block['normalized_text'] = raw, raw
    extraction.import_blocks(source['path'], [block])
    monkeypatch.setattr(EventBus, 'get_instance', classmethod(lambda cls: ctx.bus))
    viewer = ReflowableTextViewer(ctx, source_type='txt')
    viewer._load(source['path'])
    try:
        wait_for(lambda: viewer.snapshot and not viewer.loader.runner.busy)
        assert sum(len(block.exact_text) for block in viewer.snapshot['blocks']) <= 16000
        assert viewer.pager.next_cursor
        viewer.pager.next_page()
        wait_for(lambda: not viewer.loader.runner.busy)
        assert viewer.snapshot['raw_offsets'][0] == 16000
        cursor = viewer.browser.textCursor()
        cursor.setPosition(viewer.raw_view.ranges[0]['start'])
        cursor.setPosition(viewer.raw_view.ranges[-1]['end'], QTextCursor.MoveMode.KeepAnchor)
        viewer.browser.setTextCursor(cursor)
        selection = viewer.selected_source()
        assert len(selection['block_spans']) == 1
        span = selection['block_spans'][0]
        assert span['char_start'] == 16000 and selection['quote'] == raw[span['char_start']:span['char_end']]
        prepared = service.prepare_selection(selection)
        assert prepared['anchor']['navigable']
        assert viewer.show_anchor(source['path'], prepared['anchor'])
    finally:
        close_widget(viewer, viewer.loader.runner)


def test_inflight_old_reference_cannot_populate_a_retargeted_widget(ctx, service, monkeypatch):
    old = service.db.get_artifact('passage')
    service.db.upsert_artifact(ArtifactRecord(artifact_id='second', source_id=old['source_id'], source_path=old['source_path'],
        source_type='pdf', artifact_type='sentence', exact_text=old['exact_text'], locator=old['locator']))
    entered, release = threading.Event(), threading.Event()
    original = service.artifacts.resolve_references
    calls = []
    def blocked(references, **kwargs):
        calls.append([ref['artifact_id'] for ref in references])
        if len(calls) == 1:
            entered.set()
            release.wait(3)
        return original(references, **kwargs)
    monkeypatch.setattr(service.artifacts, 'resolve_references', blocked)
    widget = ArtifactReferenceWidget(ctx, service.reference, show_quote=True)
    observations = []
    widget.ready.connect(lambda: observations.append(widget.projection['row']['artifact_id']))
    widget.resize(700,400)
    widget.show()
    try:
        wait_for(entered.is_set)
        widget.set_reference({**service.reference, 'artifact_id':'second'})
        release.set()
        wait_for(lambda: widget._loaded and not widget.hydrator.runner.busy)
        assert observations and set(observations) == {'second'}
    finally:
        release.set()
        widget.close()
        widget.deleteLater()
        drain()
        wait_for(lambda: not widget.hydrator.runner.busy)


def test_dense_overlays_have_one_graphics_item_per_page_and_bounded_cache(ctx, service):
    path = service.project_manager.list_sources()[0]['path']
    with fitz.open(path) as document:
        for _ in range(15): document.new_page()
        document.saveIncr()
    service.overlays = lambda source_path, page_indices: [
        {'page': page, 'color':'#abcdef', 'rects':[[72,60,100,76]]*3000} for page in page_indices]
    viewer = QGraphicsView()
    scene = QGraphicsScene(viewer)
    viewer.setScene(scene)
    viewer.pdf_path, viewer.base_zoom = path, 1
    viewer.page_pixmaps = [QGraphicsRectItem(0,0,595,842) for _ in range(16)]
    for page in viewer.page_pixmaps: scene.addItem(page)
    layer = ProjectHighlightLayer(ctx, viewer)
    try:
        for index, page in enumerate(viewer.page_pixmaps): layer.draw(index, page)
        wait_for(lambda: not layer.pending and not layer.runner.busy)
        assert len(layer.items) <= 12 and all(len(items) <= 1 for items in layer.items.values())
        assert len(layer.rows) <= 12
        assert all(item.pixmap().width() <= 1024 for items in layer.items.values() for item in items)
    finally:
        layer.clear()
        close_widget(viewer, layer.runner)


def test_ai_setup_probes_hardware_backends_models_roles_and_voices_off_qt(ctx, monkeypatch, tmp_path):
    threads = []
    def probe(value):
        threads.append(threading.get_ident())
        return value
    models = [ModelInfo('sample','Sample model',1,'Local fixture',['chat'])]
    registry = LLMBackendRegistry()
    registry.register(BackendSpec('fixture','Fixture backend','No real backend','https://example.invalid',
        lambda:probe(True), lambda:probe('1.0'), lambda *_:pytest.fail('Install on open'), lambda *_:None,
        lambda:probe(models), [], lambda *_:pytest.fail('Download on open'), lambda *_:None, lambda:None))
    setup = SimpleNamespace(get_active_backend_id=lambda:'fixture', is_ai_disabled_by_user=lambda:False,
        get_hardware_info=lambda:probe({'ram_gb':16}), get_active_backend_catalog=lambda:[],
        get_default_chat_model=lambda:'', get_default_embedding_model=lambda:'', get_model_roles=lambda:{})
    policy = SimpleNamespace(get_project_settings=lambda:{}, set_project_settings=lambda *_:None)
    roles = SimpleNamespace(describe_role=lambda role, **_:probe({'model':'sample','recommendations':[]}),
                            recommendations_for_role=lambda _:[])
    dependencies = SimpleNamespace(list_dependencies=lambda **_:[])
    classifier = SimpleNamespace(status=lambda *_:probe({'active':'Built-in heuristic'}))
    import core.backends.tts_backend as tts
    monkeypatch.setattr(tts, 'is_piper_installed', lambda _:probe(False))
    monkeypatch.setattr(tts, 'list_installed_voices', lambda _:probe([]))
    ctx.model_readiness_service = ModelReadinessService(ctx.project_manager, dependencies, classifier, policy,
        backends=registry, setup=setup, roles=roles, user_data_dir=str(tmp_path))
    ctx.model_dependency_service, ctx.processing_policy_service = dependencies, policy
    ctx.sentence_classifier_service, ctx.model_role_service = classifier, roles
    ctx.ai_setup_service, ctx.llm_backend_registry = setup, registry
    ctx.core = SimpleNamespace(user_data_dir=str(tmp_path))
    tab = AISetupTab(ctx, {})
    try:
        wait_for(lambda: hasattr(tab,'_setup_snapshot') and not tab._setup_reader.busy and not tab._readiness_runner.busy)
        assert threads and all(thread != threading.get_ident() for thread in threads)
        assert tab._setup_snapshot['installed_models'][0].id == 'sample'
        assert 'Active' in tab._backend_cards['fixture']._status_lbl.text()
    finally:
        runners = [getattr(tab, name) for name in ('_setup_reader','_readiness_runner') if hasattr(tab,name)]
        if hasattr(tab._role_card,'_reader'): runners.append(tab._role_card._reader)
        close_widget(tab, *runners)
