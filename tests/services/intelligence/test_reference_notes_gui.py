"""Real worker/editor/overlay acceptance using the shared generated-PDF fixture."""
import threading
import time
from types import SimpleNamespace
import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QWidget, QGraphicsView, QGraphicsScene, QGraphicsRectItem
from core.events.event_bus import EventBus
from gui.managers.dialog_manager import DialogManager
from gui.components.dialogs.reference_note_dialog import ReferenceNoteDialog, open_reference_note
from gui.components.dialogs.artifact_inspector_dialog import ArtifactInspectorDialog
from gui.components.project_highlight_layer import ProjectHighlightLayer
from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
from gui.managers.keybinding_registry import build_builtin_key_specs
from .test_reference_notes import service, save

APP=QApplication.instance() or QApplication([])


def overlay_has_color(layer, expected):
    from PySide6.QtGui import QColor
    pixel = layer.items[0][0].pixmap().toImage().pixelColor(75, 65)
    color = QColor(expected)
    return pixel.alpha() > 0 and all(abs(a-b) <= 2 for a,b in zip(pixel.getRgb()[:3], color.getRgb()[:3]))


def wait_for(predicate):
    loop,poll,timeout=QEventLoop(),QTimer(),QTimer()
    poll.timeout.connect(lambda:loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(3)
    deadline = time.monotonic() + 4
    # A queued refresh can start another worker after the polling callback
    # observes idle but before exec() returns. Keep the original time budget.
    while not predicate() and time.monotonic() < deadline:
        timeout.start(max(1, int((deadline-time.monotonic())*1000)))
        loop.exec()
    poll.stop()
    timeout.stop()
    assert predicate()


@pytest.fixture
def ctx(service):
    bus=EventBus()
    service.project_manager.bus=bus
    host=QWidget()
    context=SimpleNamespace(project_manager=service.project_manager,artifact_service=service.artifacts,
        reference_note_service=service,source_anchor_resolver=service.anchors,bus=bus,
        dialog_manager=DialogManager(host),host=host)
    yield context
    bus.project_clearing_started.emit(None,None)
    host.close()
    host.deleteLater()
    APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)


def settle(dialog):
    wait_for(lambda:not dialog.runner.busy and not dialog.source.hydrator.runner.busy)


def test_dialog_prepares_and_saves_off_thread_and_inspects_real_revision(ctx,service):
    calls=[]
    original=service.save
    def recording(*args,**kwargs):
        calls.append(threading.get_ident())
        return original(*args,**kwargs)
    service.save=recording
    dialog=open_reference_note(ctx,service.reference,'Literal <tag> commentary')
    try:
        settle(dialog)
        assert dialog.preview and dialog.save_button.isEnabled() and not dialog.isModal()
        dialog.save_button.click()
        wait_for(lambda:bool(dialog.receipt) and not dialog.runner.busy)
        assert calls[0]!=threading.get_ident()
        assert service.db.get_artifact(dialog.receipt['note_id'])['exact_text']=='Literal <tag> commentary'
        assert not dialog.save_button.isEnabled()
        dialog.inspect()
        inspector=next(widget for widget in APP.topLevelWidgets() if isinstance(widget,ArtifactInspectorDialog))
        assert inspector.inspector.form is None
        wait_for(lambda:not inspector.inspector.runner.busy)
        assert inspector.inspector.row['revision']==1
        form=inspector.inspector.form
        form.controls['exact_text'].setPlainText('Revised commentary')
        inspector.inspector.save()
        wait_for(lambda:not inspector.inspector.runner.busy)
        assert service.project_manager.get_highlight(dialog.receipt['highlight_id'])['note_content']=='Revised commentary'
        inspector.close()
    finally:
        settle(dialog)
        dialog.close()


def test_changed_source_requires_reload_without_losing_note_draft(ctx,service):
    dialog=open_reference_note(ctx,service.reference,'My draft')
    try:
        settle(dialog)
        service.db.save_artifact_revision('passage',metadata={'tags':['reviewed elsewhere']})
        dialog.save()
        wait_for(lambda:not dialog.runner.busy)
        assert 'changed' in dialog.status.text() and not dialog.save_button.isEnabled()
        assert dialog.body.toPlainText()=='My draft' and not dialog.receipt
        dialog.reload()
        settle(dialog)
        assert dialog.save_button.isEnabled()
        dialog.save()
        wait_for(lambda:bool(dialog.receipt) and not dialog.runner.busy)
    finally:
        settle(dialog)
        dialog.close()


def test_close_during_accepted_save_finishes_only_that_project(ctx,service):
    entered,release=threading.Event(),threading.Event()
    original=service.save
    def slow(*args,**kwargs):
        entered.set()
        release.wait(3)
        return original(*args,**kwargs)
    service.save=slow
    dialog=open_reference_note(ctx,service.reference,'Accepted note')
    settle(dialog)
    dialog.save()
    wait_for(entered.is_set)
    worker=dialog.runner._workers[0]
    finished=threading.Event()
    worker.finished.connect(finished.set)
    ctx.bus.project_clearing_started.emit(None,None)
    release.set()
    wait_for(finished.is_set)
    assert len(service.project_manager.get_highlights())==1
    assert not dialog.receipt  # The closed widget never receives a late live result.


def test_pdf_project_layer_draws_and_invalidates_without_modifying_pdf(ctx,service,monkeypatch):
    from core.db import highlight_queries
    threads=[]
    original=highlight_queries.ensure_indexes
    def ensure(conn):
        threads.append(threading.get_ident())
        return original(conn)
    monkeypatch.setattr(highlight_queries,'ensure_indexes',ensure)
    result=save(service)
    viewer=QGraphicsView()
    scene=QGraphicsScene(viewer)
    viewer.setScene(scene)
    page=QGraphicsRectItem(0,0,600,800)
    scene.addItem(page)
    viewer.pdf_path=service.project_manager.list_sources()[0]['path']
    viewer.base_zoom=1
    viewer.page_pixmaps=[page]
    layer=ProjectHighlightLayer(ctx,viewer)
    layer.draw(0,page)
    try:
        wait_for(lambda:bool(layer.items.get(0)) and not layer.runner.busy)
        assert threads and all(identity!=threading.get_ident() for identity in threads)
        count=len(layer.items[0])
        layer.draw(0,page)
        assert len(layer.items[0])==count
        row=service.db.get_artifact(result['annotation_id'])
        service.modify(row['artifact_id'],'color',expected_revision=row['revision'],expected_note_revision=1,
            expected_project=service.project_identity,color='#123abc')
        wait_for(lambda:bool(layer.items.get(0)) and overlay_has_color(layer, '#123abc'))
        assert layer.items[0][0].parentItem() is page
    finally:
        layer.clear()
        wait_for(lambda:not layer.runner.busy)
        viewer.deleteLater()


def test_chat_save_uses_dialog_and_original_suggestion_lineage(ctx,service):
    ctx.project_manager.get_prompt_trace=lambda _:{'calls':[{'model':'actual-answer-model','step_id':'answer'}]}
    message=ChatMessageWidget('Agent',theme={},app_context=ctx)
    message.set_prompt_trace('recorded-trace')
    bubble=message.add_bubble('paper.pdf',service.reference['quote'],'Assistant note',source_meta=service.reference)
    bubble.note_edit.setPlainText('My rewrite')
    bubble.btn_save.click()
    dialog=next(widget for widget in APP.topLevelWidgets() if isinstance(widget,ReferenceNoteDialog) and not widget._closing)
    try:
        settle(dialog)
        assert dialog.origin['suggested_text']=='Assistant note'
        dialog.save()
        wait_for(lambda:bool(dialog.receipt) and not dialog.runner.busy)
        note=service.db.get_artifact(dialog.receipt['note_id'])
        assert note['metadata']['authored_by']=='user'
        assert note['metadata']['assistant_lineage']['model_id']=='actual-answer-model'
    finally:
        settle(dialog)
        dialog.close()
        message.deleteLater()


def test_linked_note_actions_are_registered():
    ids={spec.action_id for spec in build_builtin_key_specs()}
    assert {'intelligence.reference.note','intelligence.note.save','intelligence.note.reload',
        'intelligence.note.inspect','intelligence.note.delete','intelligence.note.color'}<=ids


def test_notes_fetch_includes_linked_note_and_project_close_drops_pending_refresh(ctx,service,monkeypatch):
    import fitz
    from core.services.content.notes_app_service import NotesAppService, NotesFetchWorker
    from core.events.domains.metadata_events import NotesPayload
    result=save(service)
    pm=ctx.project_manager
    path=pm.list_sources()[0]['path']
    doc=fitz.open(path)
    pm.get_doc=lambda _:doc
    pm.get_source_type=lambda _:'pdf'
    pm.get_tags_for_node=lambda _:[]
    pm.get_tags_for_doc=lambda _:[]
    worker=NotesFetchWorker(pm,'Current PDF',None,path)
    rows=[]
    worker.notes_ready.connect(rows.extend)
    worker.run()
    assert len(rows)==1 and rows[0]['highlight_id']==result['highlight_id']
    monkeypatch.setattr(EventBus,'get_instance',classmethod(lambda cls:ctx.bus))
    app=NotesAppService(pm)
    entered,release=threading.Event(),threading.Event()
    original=NotesFetchWorker.run
    def blocked(self):
        entered.set()
        release.wait(3)
        original(self)
    monkeypatch.setattr(NotesFetchWorker,'run',blocked)
    delivered=[]
    ctx.bus.notes_data_ready.connect(lambda *args:delivered.append(args))
    payload=NotesPayload(scope='Current PDF',active_pdf=path)
    app._fetch_notes(payload)
    wait_for(entered.is_set)
    app._fetch_notes(payload)
    assert app._pending_fetch is not None
    ctx.bus.project_clearing_started.emit(None,None)
    release.set()
    wait_for(lambda:app.worker is None)
    assert not delivered and app._pending_fetch is None
    doc.close()


def test_note_change_during_initial_overlay_read_cannot_cache_stale_geometry(ctx,service):
    from core.events.domains.intelligence_events import IntelligenceEvent
    save(service)
    entered,release=threading.Event(),threading.Event()
    original=service.overlays
    calls=[]
    def load(*args,**kwargs):
        result=original(*args,**kwargs)
        calls.append(1)
        if len(calls)==1:
            entered.set()
            release.wait(3)
        else:
            for row in result:row['color']='#abcdef'
        return result
    service.overlays=load
    viewer=QGraphicsView()
    scene=QGraphicsScene(viewer)
    viewer.setScene(scene)
    page=QGraphicsRectItem(0,0,600,800)
    scene.addItem(page)
    viewer.pdf_path=service.project_manager.list_sources()[0]['path']
    viewer.base_zoom=1
    viewer.page_pixmaps=[page]
    layer=ProjectHighlightLayer(ctx,viewer)
    layer.draw(0,page)
    try:
        wait_for(entered.is_set)
        layer._changed(IntelligenceEvent.LINKED_NOTE_CHANGED,None)
        release.set()
        wait_for(lambda:bool(layer.items.get(0)) and overlay_has_color(layer, '#abcdef'))
        assert len(calls)>=2
    finally:
        release.set()
        layer.clear()
        wait_for(lambda:not layer.runner.busy)
        viewer.deleteLater()
