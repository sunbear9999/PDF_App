"""Literal rendered text and worker-backed source selection integration."""
import threading
from types import SimpleNamespace

from PySide6.QtCore import QEvent
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QTextBrowser

from core.events.event_bus import EventBus
from core.events.domains.document_events import SourceEvent, DocumentEventPayload, SourcePayload
from core.models.display_settings import SourceViewerDisplaySettings
from core.models.extraction_models import DocumentBlock
from core.services.document.document_app_service import DocumentAppService
from gui.components.raw_block_view import RawBlockView
from gui.components.reflowable_text_viewer import ReflowableTextViewer
from gui.components.source_viewer_host import SourceViewerHost
from gui.components.dialogs.reference_note_dialog import open_selection_note

from .test_reference_notes import service
from .test_reference_notes_gui import ctx, APP, wait_for
from .test_block_selection_notes import block_source, image_source
from .test_legacy_note_adoption import legacy


def close_viewer(viewer):
    viewer.loader.runner.shutdown()
    wait_for(lambda: not viewer.loader.runner.busy)
    viewer.close()
    viewer.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_literal_unicode_and_crlf_coordinates_return_raw_text_and_exact_second_occurrence():
    browser = QTextBrowser()
    view = RawBlockView(browser)
    raw = 'A 😀 <b>literal</b>\r\nnext'
    blocks = [DocumentBlock(str(i),'text',None,'paragraph',raw,raw) for i in range(2)]
    view.render(blocks, SourceViewerDisplaySettings())
    assert browser.toPlainText() == 'A 😀 <b>literal</b>\nnext\nA 😀 <b>literal</b>\nnext'
    chosen = view.ranges[1]
    cursor = browser.textCursor()
    cursor.setPosition(chosen['start'] + chosen['offsets'][2])
    cursor.setPosition(chosen['end'], QTextCursor.MoveMode.KeepAnchor)
    browser.setTextCursor(cursor)
    selection = view.selection()
    assert selection == {'quote': raw[2:], 'block_spans': [{'block_id':'1','char_start':2,'char_end':len(raw)}]}
    assert view.show_spans([dict(selection['block_spans'][0], quote=raw[2:])])
    assert browser.textCursor().selectionStart() == chosen['start'] + 2
    assert not view.show_spans([dict(selection['block_spans'][0], quote='wrong text')])
    browser.deleteLater()


def test_text_viewer_loads_off_thread_and_selection_opens_shared_guarded_dialog(ctx, block_source, service, monkeypatch):
    source, selection, _ = block_source
    monkeypatch.setattr(EventBus, 'get_instance', classmethod(lambda cls: ctx.bus))
    threads = []
    original = service.selection_source_snapshot
    def snapshot(source_path, block_ids=None):
        threads.append(threading.get_ident())
        return original(source_path, block_ids)
    service.selection_source_snapshot = snapshot
    viewer = ReflowableTextViewer(ctx, source_type='txt')
    try:
        ctx.bus.source_opened.emit(SourceEvent.OPENED, DocumentEventPayload(path=source['path'], source_type='txt'))
        wait_for(lambda: bool(viewer.snapshot) and not viewer.loader.runner.busy)
        assert all(thread != threading.get_ident() for thread in threads)
        item = viewer.raw_view.ranges[1]
        cursor = viewer.browser.textCursor()
        cursor.setPosition(item['start'])
        cursor.setPosition(item['end'], QTextCursor.MoveMode.KeepAnchor)
        viewer.browser.setTextCursor(cursor)
        assert viewer.selected_source() == selection
        captured = []
        import gui.components.note_popover as popovers
        monkeypatch.setattr(popovers, 'open_note_popover', lambda ctx, host, **kw: captured.append(kw['selection']))
        viewer.annot_manager.create_highlight_from_selection(prompt_note=True)
        assert captured == [{**selection, 'color': '#ffe500'}] and not service.project_manager.get_highlights()
        assert viewer.show_anchor(source['path'], {'spans':[dict(selection['block_spans'][0], quote=selection['quote'])]})
        ctx.bus.project_clearing_started.emit(None, None)
        assert not viewer.snapshot and not viewer.browser.toPlainText()
    finally:
        close_viewer(viewer)


def test_source_host_carries_anchor_through_open_service_without_search(ctx, block_source, monkeypatch):
    source, selection, _ = block_source
    anchor = {'navigable':True, 'source_type':'txt', 'source_id':source['id'], 'source_path':source['path'],
              'spans':[dict(selection['block_spans'][0], quote=selection['quote'])]}
    captured = []
    ctx.bus.source_action_requested.connect(lambda intent, payload: captured.append(payload))
    host = SimpleNamespace(jumps=0, _ctx=ctx, bus=ctx.bus, _viewers={'txt':SimpleNamespace(show_anchor=lambda *_: None)})
    assert SourceViewerHost.navigate_to_target(host, anchor)
    assert captured[0].context['source_anchor'] == anchor
    pm = ctx.project_manager
    pm.set_active_file = lambda _: None
    pm.get_source_type = lambda _: 'txt'
    # The service must preserve the anchor until the matching viewer loads.
    opened = []
    ctx.bus.source_opened.connect(lambda event, payload: opened.append(payload))
    DocumentAppService._open_source(SimpleNamespace(pm=pm,bus=ctx.bus), source['path'], context=captured[0].context)
    assert opened[0].context['source_anchor'] == anchor


def test_legacy_dialog_previews_actual_quote_and_imports_only_on_save(ctx, service, legacy):
    dialog = open_selection_note(ctx, legacy['legacy_selection'], legacy['content'])
    try:
        wait_for(lambda: bool(dialog.preview) and not dialog.runner.busy)
        assert dialog.windowTitle() == 'Adopt physical annotation'
        assert dialog._selection_quote.toPlainText() == dialog.preview['reference']['quote']
        assert 'Old display label' != dialog._selection_quote.toPlainText()
        assert not service.project_manager.get_highlights()
        dialog.save_button.click()
        wait_for(lambda: bool(dialog.receipt) and not dialog.runner.busy)
        assert service.db.get_artifact(dialog.receipt['note_id'])['metadata']['authored_by'] == 'unknown'
    finally:
        dialog.close()
        wait_for(lambda: not dialog.runner.busy)
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_image_viewer_uses_verified_block_for_click_and_source_anchor(ctx, image_source, monkeypatch):
    from gui.components.image_viewer import ImageViewer
    source, selection, _ = image_source
    monkeypatch.setattr(EventBus, 'get_instance', classmethod(lambda cls: ctx.bus))
    viewer = ImageViewer(ctx)
    captured = []
    import gui.components.note_popover as popovers
    monkeypatch.setattr(popovers, 'open_note_popover', lambda ctx, host, **kw: captured.append(kw['selection']))
    try:
        viewer._load(source['path'])
        wait_for(lambda: bool(viewer.snapshot) and not viewer.loader.runner.busy)
        viewer._on_word_clicked(viewer._blocks[0])
        assert captured == [{**selection, 'color': '#ffe500'}]
        span = dict(selection['block_spans'][0], quote=selection['quote'], rects=[viewer._blocks[0].bbox])
        assert viewer.show_anchor(source['path'], {'spans':[span]})
        assert not viewer.show_anchor(source['path'], {'spans':[dict(span, quote='Incorrect text')]})
        # Clearing a scene invalidates the C++ flash item before its timer fires.
        viewer._clear_source()
        assert not viewer.snapshot and not viewer.scene.items()
    finally:
        close_viewer(viewer)


def test_closing_text_view_during_source_read_suppresses_late_delivery(ctx, block_source, service, monkeypatch):
    source, _, _ = block_source
    entered, release = threading.Event(), threading.Event()
    original = service.selection_source_snapshot
    def blocked(source_path, block_ids=None):
        entered.set()
        release.wait(3)
        return original(source_path, block_ids)
    monkeypatch.setattr(service, 'selection_source_snapshot', blocked)
    viewer = ReflowableTextViewer(ctx, source_type='txt')
    try:
        viewer._load(source['path'])
        wait_for(entered.is_set)
        ctx.bus.project_clearing_started.emit(None, None)
        release.set()
        wait_for(lambda: not viewer.loader.runner.busy)
        assert not viewer.snapshot and not viewer.browser.toPlainText()
    finally:
        release.set()
        close_viewer(viewer)


def test_hidden_book_renderer_skips_normal_open_and_exact_anchor_navigation():
    from gui.components.book_view_widget import BookViewWidget
    settings = SourceViewerDisplaySettings()
    calls = []
    book = SimpleNamespace(_ctx=SimpleNamespace(source_viewer_settings_service=SimpleNamespace(get_settings=lambda: settings)),
                           _load=lambda *args: calls.append(args))
    payload = DocumentEventPayload(path='notes.txt', source_type='txt')
    BookViewWidget._on_source_opened(book, SourceEvent.OPENED, payload)
    assert not calls
    settings.reading_mode = 'book'
    payload.context['source_anchor'] = {'spans':[]}
    BookViewWidget._on_source_opened(book, SourceEvent.OPENED, payload)
    assert not calls
    payload.context.clear()
    BookViewWidget._on_source_opened(book, SourceEvent.OPENED, payload)
    assert calls == [('notes.txt', 'txt')]
