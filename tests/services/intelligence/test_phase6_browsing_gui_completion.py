"""GUI paging, preserved drafts, guarded copies and plugin lifecycle acceptance."""
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QWidget, QVBoxLayout, QGroupBox, QLabel, QPushButton

from core.events.event_bus import EventBus
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.model_readiness_service import ModelReadinessService
from gui.components.artifact_inspector import ArtifactInspector
from gui.components.artifact_reference import ArtifactReferenceWidget
from gui.components.dialogs.linked_note_dialog import open_linked_note, open_linked_notes
from gui.components.sentence_role_setup_card import SentenceRoleSetupCard
from gui.components.workspace_note_copy import WorkspaceNoteCopy, open_workspace_note
from gui.docks.notes_dock import NotesTab, NoteBubble
from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
from gui.docks.unified_research.components.note_bubble import NoteBubbleWidget
from gui.components.source_viewer_host import SourceViewerHost
from gui.components.paged_collection import PagedCollection
from .test_reference_notes import service, save
from .test_reference_notes_gui import ctx, APP, wait_for
from .test_phase6_browsing_completion import tags


def drain():
    APP.processEvents()
    wait_for(lambda: not any(widget.selection_timer.isActive() for widget in APP.allWidgets() if isinstance(widget, PagedCollection)))
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def close_widget(widget, *runners):
    for runner in runners:
        runner.shutdown()
    for runner in runners:
        wait_for(lambda: not runner.busy)
    widget.close()
    widget.deleteLater()
    drain()


def test_notes_pages_keep_one_detail_and_recover_from_empty_filters(ctx, service, monkeypatch):
    tags(service.project_manager)
    for index in range(32):
        save(service, body=f'Commentary {index}')
    monkeypatch.setattr(EventBus, 'get_instance', classmethod(lambda cls: ctx.bus))
    ctx.viewer = SimpleNamespace(current_source_path=service.project_manager.list_sources()[0]['path'])
    tab = NotesTab(ctx)
    tab.resize(700, 800)
    tab.show()
    try:
        wait_for(lambda: tab.collection.model.rowCount() == 25 and not tab.runner.busy)
        drain()
        assert len(tab.findChildren(NoteBubble)) == 1
        tab.collection.pager.next.click()
        wait_for(lambda: tab.collection.model.rowCount() == 7 and not tab.runner.busy)
        drain()
        assert len(tab.findChildren(NoteBubble)) == 1
        tab.tag_combo.setEditText('nonexistent-tag')
        tab.refresh_notes()
        wait_for(lambda: tab.collection.model.rowCount() == 0 and not tab.runner.busy)
        tab.tag_combo.setCurrentText('All Tags')
        tab.refresh_notes()
        wait_for(lambda: tab.collection.model.rowCount() == 25 and not tab.runner.busy)
        assert tab._can_use_notes_layout()
        assert QAccessible.queryAccessibleInterface(tab.collection.view).text(QAccessible.Text.Name)
        tab.refresh_tag_list()
        wait_for(lambda: not tab.runner.busy and tab.collection.model.rowCount() == 25)
    finally:
        close_widget(tab, tab.runner)
        coordinator = getattr(ctx, 'reference_hydrator', None)
        if coordinator:
            wait_for(lambda: not coordinator.runner.busy)


def test_revision_history_is_one_selected_detail_per_page(ctx, service):
    result = save(service)
    for index in range(56):
        service.artifacts.execute_review_command(result['note_id'], 'save', changes={'exact_text':f'Review {index}'})
    inspector = ArtifactInspector(app_context=ctx)
    inspector.show_record(service.db.get_artifact(result['note_id']), load_context=False)
    inspector.runner.start('inspect_artifact', artifact_id=result['note_id'], history=True)
    try:
        wait_for(lambda: hasattr(inspector, 'history_view') and not inspector.runner.busy)
        drain()
        assert inspector.history_view.model.rowCount() == 25
        assert len(inspector.history_view.findChildren(QGroupBox)) < 12
        inspector.history_view.pager.next.click()
        wait_for(lambda: not inspector.runner.busy)
        assert inspector.history_view.model.rowCount() == 25
        inspector.history_view.pager.next.click()
        wait_for(lambda: not inspector.runner.busy)
        assert inspector.history_view.model.rowCount() == 6
    finally:
        close_widget(inspector, inspector.runner, inspector.raw_runner)


def citations(service, count):
    return [{'doc_name':'paper.pdf', 'quote':service.reference['quote'], 'note':f'Suggestion {index}',
             'source_meta':dict(service.reference)} for index in range(count)]


def test_many_citations_and_repeated_small_batches_are_bounded_and_keep_drafts(ctx, service):
    message = ChatMessageWidget('Agent', theme={}, app_context=ctx)
    message.resize(800, 900)
    message.show()
    try:
        message.set_citations(citations(service, 3))
        first = message.bubbles_layout.itemAt(0).widget()
        first.note_edit.setPlainText('Unsaved manual correction')
        message.set_citations(citations(service, 500))
        drain()
        collection = message._citation_collection
        assert collection.browser.model.rowCount() == 25
        assert len(message.findChildren(NoteBubbleWidget)) == 1
        assert collection.bubble.note_edit.toPlainText() == 'Unsaved manual correction'
        collection.browser.pager.next.click()
        collection.browser.pager.previous.click()
        drain()
        assert collection.bubble.note_edit.toPlainText() == 'Unsaved manual correction'
        for _ in range(5):
            message.set_citations(citations(service, 1))
        drain()
        assert len(collection.items) == 508 and len(message.findChildren(NoteBubbleWidget)) == 1
    finally:
        message.close()
        message.deleteLater()
        drain()
        coordinator = getattr(ctx, 'reference_hydrator', None)
        if coordinator:
            wait_for(lambda: not coordinator.runner.busy)


def test_plugin_unload_preserves_draft_but_rejects_stale_forms(ctx, service):
    definition = {'plugin_id':'p', 'review_fields':[{'path':'metadata.category','label':'Category','kind':'choice','choices':['one','two']}]}
    service.artifacts.register_artifact_type('p.fact', definition)
    service.db.upsert_artifact(ArtifactRecord(artifact_id='plugin-artifact', artifact_type='p.fact', exact_text='A source observation', metadata={'category':'one'}))
    inspector = ArtifactInspector(app_context=ctx)
    inspector.show_record(service.db.get_artifact('plugin-artifact'), load_context=False)
    inspector.form.controls['metadata.category'].setCurrentText('two')
    generation = inspector._schema_generation
    service.artifacts.unregister_artifact_type('p.fact', plugin_id='p')
    try:
        APP.processEvents()
        assert inspector.form.has_changes and not inspector.form.isEnabled()
        inspector.save()
        assert 'changed' in inspector.status.text().lower()
        with pytest.raises(ValueError, match='fields changed'):
            service.artifacts.execute_review_command('plugin-artifact', 'save', changes={'metadata':{'category':'two'}}, expected_schema_generation=generation)
        service.artifacts.register_artifact_type('p.fact', definition)
        inspector.reset()
        wait_for(lambda: not inspector.runner.busy)
        assert inspector.form.isEnabled() and not inspector.form.has_changes
    finally:
        close_widget(inspector, inspector.runner, inspector.raw_runner)


def test_multi_note_management_reuses_one_window_and_changes_its_reference(ctx, service):
    first, second = save(service, body='First commentary'), save(service, body='Second commentary')
    dialog = open_linked_notes(ctx, [first['highlight_id'], second['highlight_id']])
    try:
        wait_for(lambda: dialog._snapshot_current and not dialog.runner.busy)
        assert dialog.body.toPlainText() == 'First commentary'
        dialog.next_selected()
        wait_for(lambda: not dialog.runner.busy and dialog.body.toPlainText() == 'Second commentary')
        assert dialog.reference.reference.artifact_id == second['annotation_id']
        assert dialog.reference.quote_label.text() == dialog.reference.reference.quote
        assert len([w for w in APP.topLevelWidgets() if type(w) is type(dialog) and w.isVisible()]) == 1
        dialog.previous_selected()
        wait_for(lambda: not dialog.runner.busy and dialog.body.toPlainText() == 'First commentary')
    finally:
        dialog.close()
        wait_for(lambda: not dialog.runner.busy and not dialog.reference.hydrator.runner.busy)
        drain()


class Canvas(QWidget):
    def __init__(self, node):
        super().__init__()
        self.nodes, self.operations = {node.node_id:node}, []

    def save_state_for_undo(self):
        self.operations.append('undo')

    def _mark_workspace_dirty(self, **kwargs):
        self.operations.append('save')


def test_refresh_workspace_copy_is_explicit_and_rechecks_both_sides(ctx, service):
    result = save(service, body='Canonical commentary')
    node = SimpleNamespace(node_id='canvas-copy', highlight_id=result['highlight_id'], note='My independent copy',
        color='#ffffff', entity_properties={}, setBrush=lambda _: None, refresh_layout=lambda: None)
    view = Canvas(node)
    dialog = open_linked_note(ctx, result['highlight_id'], parent=view)
    controller = WorkspaceNoteCopy(ctx, dialog, view, node)
    try:
        wait_for(lambda: controller.preview and not controller.runner.busy and not dialog.runner.busy)
        assert node.note == 'My independent copy'
        node.note = 'Changed locally after preview'
        controller.refresh()
        wait_for(lambda: not controller.runner.busy)
        assert node.note == 'Changed locally after preview' and not view.operations
    finally:
        controller.runner.shutdown()
        dialog.close()
        wait_for(lambda: not controller.runner.busy and not dialog.runner.busy)
        view.deleteLater()
        drain()


def test_model_readiness_checks_run_in_a_worker_even_without_a_project(ctx):
    threads = []
    classifier = SimpleNamespace(status=lambda enabled: threads.append(threading.get_ident()) or {'active':'Built-in heuristic (no model)'})
    readiness = ModelReadinessService(None, None, classifier, None)
    context = SimpleNamespace(model_readiness_service=readiness, processing_policy_service=None)
    card = SentenceRoleSetupCard(context, {})
    try:
        wait_for(lambda: not card._reader.busy)
        assert threads and all(thread != threading.get_ident() for thread in threads)
        assert 'Built-in heuristic' in card.status.text()
    finally:
        close_widget(card, card._reader)


def test_switching_back_from_book_uses_the_registered_original_format():
    calls = []
    settings = SimpleNamespace(reading_mode='book')
    host = SimpleNamespace(_settings_service=SimpleNamespace(get_settings=lambda:settings,set_settings=lambda *_:None),
        _current_source_type='__book__', _previous_source_type='docx', current_source_path='/source.docx',
        _viewers={'docx':SimpleNamespace(_load=lambda path:calls.append(path))},
        pdf_viewer=None, stacked=SimpleNamespace(setCurrentWidget=lambda _:None))
    SourceViewerHost._on_reading_mode_changed(host, 'Normal')
    assert host._current_source_type == 'docx' and calls == ['/source.docx']


@pytest.mark.parametrize('change_canonical', [False, True])
def test_workspace_copy_refresh_checks_canonical_revision_and_preserves_other_copies(ctx, service, change_canonical):
    result = save(service, body='Canonical commentary')
    def copy(identity):
        return SimpleNamespace(node_id=identity, highlight_id=result['highlight_id'], note=identity,
            color='#ffffff', entity_properties={}, setBrush=lambda _: None, refresh_layout=lambda: None)
    first, second = copy('first'), copy('second')
    view = Canvas(first)
    view.nodes[second.node_id] = second
    one, two = open_workspace_note(ctx, view, first), open_workspace_note(ctx, view, second)
    try:
        assert one is not two and open_workspace_note(ctx, view, first) is one
        wait_for(lambda: one._workspace_copy.preview and two._workspace_copy.preview
            and not any(r.busy for r in (one.runner, two.runner, one._workspace_copy.runner, two._workspace_copy.runner)))
        if change_canonical:
            service.artifacts.execute_review_command(result['note_id'], 'save', changes={'exact_text':'Changed since preview'})
        two._workspace_copy.refresh()
        wait_for(lambda: not two._workspace_copy.runner.busy)
        assert first.note == 'first'
        assert second.note == ('second' if change_canonical else 'Canonical commentary')
        assert view.operations == ([] if change_canonical else ['undo','save'])
        assert service.note_snapshot(result['highlight_id'])['content'] == ('Changed since preview' if change_canonical else 'Canonical commentary')
    finally:
        runners = [one.runner, two.runner, one._workspace_copy.runner, two._workspace_copy.runner]
        for runner in runners: runner.shutdown()
        for dialog in (one,two): dialog.close()
        wait_for(lambda: not any(runner.busy for runner in runners))
        view.deleteLater()
        drain()


def test_workspace_reload_and_undo_do_not_scan_physical_annotations():
    from gui.workspace.workspace_view import WorkspaceView
    calls = []
    model = object()
    view = SimpleNamespace(_pm=lambda: SimpleNamespace(project_filepath='project'), current_workspace_id=1,
        workspace_service=SimpleNamespace(load_workspace=lambda _:model),
        workspace_annotation_service=SimpleNamespace(get_annotation_index=lambda:pytest.fail('Unbounded source scan')),
        _populate_workspace_tabs=lambda:None, sync_with_project=lambda saved, observations:calls.append((saved, observations)),
        _mark_workspace_dirty=lambda **_:None)
    WorkspaceView._sync_workspace(view)
    WorkspaceView._handle_state_restored(view, model)
    assert calls == [(model, {}), (model, {})]


def test_saved_chat_loader_uses_worker_and_replays_pages_without_writing(ctx, service):
    from gui.docks.unified_research.tabs.base_tab import BaseTab
    from core.db.chat_queries import page
    pm = service.project_manager
    pm.query_chat_history = lambda tab_name, cursor='', limit=12:page(pm, tab_name, cursor, limit)
    pm._conn.execute('CREATE TABLE chat_messages(id INTEGER PRIMARY KEY,tab_name,role,content,ui_format,trace_id,ui_payload)')
    pm._conn.executemany('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',
        [(i,'chat','user' if i%2 else 'assistant',f'Message {i}','text',None,None) for i in range(1,32)])
    for name in ('theme_manager','blueprint_manager','prompt_manager','llm_manager','ui_router'):
        setattr(ctx, name, None)
    pm.save_chat_message = lambda *_:pytest.fail('Replay must never persist a message')
    threads = []
    original = service.query_chat_history
    def query(**kwargs):
        threads.append(threading.get_ident())
        return original(**kwargs)
    service.query_chat_history = query
    tab = BaseTab(ctx, target_id='chat')
    outer = QVBoxLayout(tab)
    tab.chat_layout = QVBoxLayout()
    outer.addLayout(tab.chat_layout)
    tab.chat_layout.addStretch()
    tab.load_paged_history()
    loader = tab._history_loader
    try:
        wait_for(lambda: not loader.runner.busy and not loader.timer.isActive() and tab.chat_layout.count()>1)
        assert tab.chat_layout.count() <= 13 and loader.pager.next_cursor
        assert threads and all(thread != threading.get_ident() for thread in threads)
        loader.pager.next.click()
        wait_for(lambda: not loader.runner.busy and not loader.timer.isActive())
        drain()
        assert tab.chat_layout.count() <= 13 and not tab._replaying_history
        ctx.bus.project_clearing_started.emit(None,None)
        assert tab.chat_layout.count() == 1 and not loader.timer.isActive()
    finally:
        close_widget(tab, loader.runner)


def test_fast_selection_changes_build_only_the_final_detail(ctx):
    browser = PagedCollection(ctx)
    chosen = []
    browser.selected.connect(chosen.append)
    browser.apply({'items':[{'title':str(i)} for i in range(3)]})
    assert not chosen and not browser.detail.isEnabled()
    browser.view.setCurrentIndex(browser.model.index(1))
    browser.view.setCurrentIndex(browser.model.index(2))
    wait_for(lambda: bool(chosen))
    assert chosen == [2] and browser.detail.isEnabled()
    browser.view.setCurrentIndex(browser.model.index(0))
    browser.apply({'items':[]})
    assert not browser.selection_timer.isActive()
    browser.deleteLater()
    drain()


def test_inspector_bounds_nested_metadata_and_previews_without_modifying_source(ctx, service):
    inspector = ArtifactInspector(app_context=ctx)
    row = dict(service.db.get_artifact('passage'))
    deep = 'End of deeply nested details'
    for _ in range(100): deep = {'nested':deep}
    row['exact_text'] = 'Long source quote '*10000
    row['metadata'] = {'nested':deep, 'many':[{'value':i} for i in range(10000)]}
    inspector.show_record(row, load_context=False)
    try:
        assert len(inspector.findChildren(QPushButton)) < 150
        labels = inspector.findChildren(QLabel)
        assert any('Preview only' in label.text() for label in labels)
        assert max(len(label.text()) for label in labels) < 4200
        assert inspector.row['exact_text'] == row['exact_text']
        assert inspector.row['metadata']['many'][-1]['value'] == 9999
    finally:
        close_widget(inspector, inspector.runner, inspector.raw_runner)
