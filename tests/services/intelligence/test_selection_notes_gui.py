"""Shared selection editor, segment-aware media saves and workspace safeguards."""
import threading
import json
from types import SimpleNamespace

from PySide6.QtCore import QEvent
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QWidget

from core.events.domains.document_events import DocumentPayload
from core.events.event_bus import EventBus
from core.models.intelligence_models import ArtifactRecord
from core.models.extraction_models import SourceLocation
from core.services.document.document_app_service import DocumentAppService
from core.services.gui_bridge.workspace_annotation_service import WorkspaceAnnotationService
from gui.components.annotation_manager import AnnotationManager
from gui.components.dialogs.reference_note_dialog import open_selection_note
from gui.components.dialogs.linked_note_dialog import open_linked_note
from gui.components.video_player import VideoPlayer
from gui.workspace.workspace_view import WorkspaceView

from .test_reference_notes import service
from .test_reference_notes_gui import ctx, APP, wait_for
from .test_selection_notes import pdf_selection, save_selection


def cleanup(dialog):
    dialog.close()
    wait_for(lambda: not dialog.runner.busy)
    actions = getattr(dialog, 'note_actions', None)
    if actions:
        wait_for(lambda: not actions.runner.busy)
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_manual_editor_checks_and_saves_pdf_selection_off_thread(ctx, service):
    threads = []
    original = service.prepare_selection
    def prepare(selection):
        threads.append(threading.get_ident())
        return original(selection)
    service.prepare_selection = prepare
    dialog = open_selection_note(ctx, pdf_selection(service), 'Literal <b>commentary</b>')
    try:
        wait_for(lambda: bool(dialog.preview) and not dialog.runner.busy)
        assert not dialog.isModal() and dialog.source is None
        assert 'Manual selection' in dialog.status.text() and 'Page 1' in dialog.status.text()
        dialog.save_button.click()
        wait_for(lambda: bool(dialog.receipt) and not dialog.runner.busy)
        assert all(thread != threading.get_ident() for thread in threads)
        assert service.note_snapshot(dialog.receipt['highlight_id'])['content'] == 'Literal <b>commentary</b>'
    finally:
        cleanup(dialog)


def test_pdf_selection_button_opens_note_box_without_legacy_write(ctx, service, monkeypatch):
    import gui.components.note_popover as popovers
    selection = pdf_selection(service)
    captured = []
    monkeypatch.setattr(popovers, 'open_note_popover', lambda context, host, **kw: captured.append((context, kw['selection'])))
    from PySide6.QtWidgets import QGraphicsView
    viewer = QGraphicsView()
    viewer.pdf_path = selection['source_path']
    manager = AnnotationManager(viewer, ctx)
    manager.current_page_idx = 0
    manager.selected_words = [(*rect, word) for rect, word in zip(selection['rects'], selection['quote'].split())]
    manager.apply_highlight((1., .8, 0.))
    assert captured[0][0] is ctx
    assert captured[0][1]['quote'] == selection['quote'] and captured[0][1]['color'] == '#ffcc00'
    assert not service.project_manager.get_highlights()
    viewer.deleteLater()
    manager.deleteLater()


def test_transcript_selection_uses_selected_segment_not_playback_and_omits_timestamp(ctx, monkeypatch):
    import gui.components.video_player as video
    monkeypatch.setattr(video, 'QMediaPlayer', None)
    monkeypatch.setattr(video, 'QVideoWidget', None)
    captured = []
    import gui.components.note_popover as popovers
    monkeypatch.setattr(popovers, 'open_note_popover', lambda context, host, **kwargs: captured.append(kwargs['selection']) or True)
    player = VideoPlayer(ctx)
    player.video_path, player.source_id = '/recording.wav', 'media'
    player.segments = [{'start': .125, 'end': 2.875, 'text': 'The opening statement.'},
                       {'start': 3.25, 'end': 6.75, 'text': 'A 🐻 separate second statement.'}]
    player._render_transcript()
    block = player.transcript_view.document().begin().next()
    cursor = QTextCursor(player.transcript_view.document())
    cursor.setPosition(block.position())
    cursor.setPosition(block.position() + block.length()-1, QTextCursor.MoveMode.KeepAnchor)
    player.transcript_view.setTextCursor(cursor)
    player.save_note_at_current_time()
    assert captured == [{'source_path': '/recording.wav', 'source_id': 'media',
                         'quote': 'A 🐻 separate second statement.', 'segment_indices': [1], 'color': '#ffe500'}]
    player.deleteLater()


def test_workspace_manager_uses_revision_guards_reload_and_shared_note_editor(ctx, service):
    receipt = save_selection(service, pdf_selection(service))
    dialog = open_linked_note(ctx, receipt['highlight_id'])
    try:
        wait_for(lambda: dialog.note_actions is not None and not dialog.runner.busy)
        assert dialog.body.toPlainText() == 'My note'
        snapshot = service.note_snapshot(receipt['highlight_id'])
        service.artifacts.execute_review_command(snapshot['note_id'], 'save', changes={'exact_text': 'Newer note'},
            expected_revision=snapshot['note_revision'])
        dialog.note_actions.delete()
        wait_for(lambda: not dialog.note_actions.runner.busy)
        assert service.project_manager.get_highlight(receipt['highlight_id'])
        assert 'changed' in dialog.note_actions.status.text()
        dialog.reload()
        wait_for(lambda: not dialog.runner.busy and dialog.body.toPlainText() == 'Newer note')
        dialog.note_actions.delete()
        wait_for(lambda: not dialog.note_actions.runner.busy)
        assert not service.project_manager.get_highlight(receipt['highlight_id'])
        assert not dialog.note_actions.available
    finally:
        cleanup(dialog)


def test_missing_linked_note_manager_fails_cleanly_without_enabled_actions(ctx):
    dialog = open_linked_note(ctx, 'LinkedNote|missing')
    try:
        wait_for(lambda: not dialog.runner.busy)
        assert dialog.note_actions is None and 'Choose' in dialog.status.text()
    finally:
        cleanup(dialog)


def test_workspace_compatibility_rejects_quote_search_and_only_opens_recorded_reference():
    opened, managed = [], []
    pm = SimpleNamespace(get_doc=lambda *_: (_ for _ in ()).throw(AssertionError('Physical PDF access')))
    adapter = WorkspaceAnnotationService(SimpleNamespace(project_manager=pm), EventBus(),
        reference_note_opener=lambda *args, **kwargs: opened.append((args, kwargs)) or True,
        linked_note_manager=lambda identity: managed.append(identity))
    assert not adapter.add_ai_annotation('quote', 'body', target_doc_name='paper.pdf')
    reference = {'artifact_id': 'a', 'quote': 'quote'}
    assert adapter.add_ai_annotation('quote', 'body', reference=reference)
    assert opened[0][0][0]['artifact_id'] == 'a' and opened[0][1]['origin']['kind'] == 'assistant'
    assert not adapter.add_ai_annotation('different', 'body', reference=reference)
    assert not adapter.add_ai_annotation('quote', 'body', reference=reference, forced_annot_id='AINote|old')
    nodes = [SimpleNamespace(pdf_path='/paper.pdf', quote='quote')]
    assert adapter.attach_native_ai_annotations(nodes) is nodes
    assert adapter.delete_highlight_permanently('LinkedNote|x') is False and managed == ['LinkedNote|x']


def test_workspace_delete_request_does_not_remove_nodes_before_guarded_note_action():
    calls = []
    nodes = {'workspace-copy': object()}
    view = SimpleNamespace(nodes=nodes, workspace_annotation_service=SimpleNamespace(manage_linked_note=calls.append))
    WorkspaceView._delete_highlight_permanently(view, 'LinkedNote|x')
    assert calls == ['LinkedNote|x'] and len(nodes) == 1


def test_workspace_linked_note_nodes_keep_canonical_identity_and_do_not_mirror_physical_notes():
    source = SimpleNamespace(id='s')
    adapter = WorkspaceAnnotationService(SimpleNamespace(project_manager=SimpleNamespace(
        get_source_entity_by_path=lambda _: source)))
    row = {'id': 'LinkedNote|x', 'doc_id': '/paper.pdf', 'text_content': 'Source quote', 'content': 'Note', 'page_num': 0}
    node = adapter.node_model_from_annotation(row, 1)
    assert node.entity_properties['artifact_ref']['artifact_id'] == ArtifactRecord.stable_id('s', 'annotation', 'highlights', 'LinkedNote|x')
    assert adapter.get_pdf_annotation_note('LinkedNote|x', '/paper.pdf', 0) == ''
    adapter.mirror_note_edit_to_notes(node)
    row['rect_coords'] = json.dumps({'reference_anchor': {'source_id': 'stored-source'}})
    adapter.pm.get_source_entity_by_path = lambda _: (_ for _ in ()).throw(AssertionError('No graph-source lookup'))
    node = adapter.node_model_from_annotation(row, 1)
    assert node.source_id == 'stored-source'
    assert node.entity_properties['artifact_ref']['source_id'] == 'stored-source'


def test_annotation_index_browsing_is_read_only():
    pm = SimpleNamespace(get_highlights=lambda: {}, upsert_highlight=lambda *_: (_ for _ in ()).throw(AssertionError('Browse write')))
    adapter = WorkspaceAnnotationService(SimpleNamespace(project_manager=pm))
    adapter.get_physical_annotations = lambda: {'UserNote|x': {'id': 'UserNote|x', 'content': 'Legacy note'}}
    assert adapter.get_annotation_index()['UserNote|x']['content'] == 'Legacy note'


def test_legacy_pdf_write_and_quote_search_intents_cannot_bypass_guarded_commands():
    notices, reflowable = [], []
    bus = EventBus()
    bus.status_message_requested.connect(lambda text, _: notices.append(text))
    adapter = SimpleNamespace(bus=bus, _create_reflowable_highlight=lambda *args: reflowable.append(args),
                              pm=SimpleNamespace(detect_source_type=lambda _: 'pdf'))
    DocumentAppService._create_highlight(adapter, DocumentPayload(path='/paper.pdf', page_num=0, rects=[[1,2,3,4]]))
    DocumentAppService._create_highlight_from_text(adapter, DocumentPayload(doc_name='paper.pdf', text='A quote'))
    DocumentAppService._create_highlight_from_text(adapter, DocumentPayload(path='/paper.pdf', text='A quote',
        context={'artifact_ref': {'artifact_id': 'a'}}))
    DocumentAppService._create_highlight_from_text(adapter, DocumentPayload(path='/paper.pdf', text='A quote',
        locator=SourceLocation(doc_id='/paper.pdf', char_start=0, char_end=7)))
    assert len(notices) == 4 and not reflowable
