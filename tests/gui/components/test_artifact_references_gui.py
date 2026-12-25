"""References share background state, exact navigation and safe historical text."""
import sqlite3
import threading
import shiboken6
from types import SimpleNamespace
import pytest
from PySide6.QtCore import QEvent, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QWidget, QScrollArea, QVBoxLayout
from core.db.intelligence_db import IntelligenceDB
from core.events.event_bus import EventBus
from core.events.domains.intelligence_events import IntelligenceEvent, ArtifactReviewPayload
from core.help.help_registry import HelpRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from core.plugins.papyrus_api import _PluginIntelligenceNamespace
from core.plugins.artifact_type_registration import cleanup
from gui.components.artifact_reference import ArtifactReferenceWidget
from gui.components.artifact_form import ArtifactForm
from gui.components.dialogs.artifact_reference_dialog import ArtifactReferenceDialog
from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
from gui.docks.unified_research.components.universal_search_components import ReusableCitationCard
from gui.docks.unified_research.tabs.base_tab import BaseTab
from gui.managers.dialog_manager import DialogManager
from gui.managers.keybinding_registry import build_builtin_key_specs

APP = QApplication.instance() or QApplication([])


def wait_for(predicate):
    loop, poll, timeout = QEventLoop(), QTimer(), QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll.start(3)
    timeout.start(4000)
    loop.exec()
    poll.stop()
    assert predicate()


@pytest.fixture
def ctx():
    pm = SimpleNamespace(_conn=sqlite3.connect(':memory:',check_same_thread=False),db_lock=threading.RLock())
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    service.db.upsert_artifact(ArtifactRecord(artifact_id='a',source_id='s',artifact_type='sentence',
        exact_text='Original <b>literal</b> quote.',model_name='none',extractor_name='rules'))
    context = SimpleNamespace(project_manager=pm,artifact_service=service,bus=EventBus(),
        help_service=SimpleNamespace(help_registry=HelpRegistry(),ui_target_registry=UITargetRegistry()))
    context.host = QWidget()
    context.dialog_manager = DialogManager(context.host)
    yield context
    context.bus.project_clearing_started.emit(None, None)
    APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    pm._conn.close()


def close(widget):
    widgets = widget.findChildren(ArtifactReferenceWidget)
    if isinstance(widget,ArtifactReferenceWidget): widgets.append(widget)
    for child in widgets: child._project_closed()
    wait_for(lambda:all(not child.hydrator.runner.busy for child in widgets))
    widget.close()
    widget.deleteLater()
    APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)


def test_shared_widget_reads_off_thread_shows_current_state_and_exact_jump(ctx):
    calls, jumps = [], []
    original = ctx.artifact_service.resolve_references
    def resolve(references, **kwargs):
        calls.append(threading.get_ident())
        return original(references, **kwargs)
    ctx.artifact_service.resolve_references = resolve
    widget = ArtifactReferenceWidget(ctx,{'artifact_id':'a','quote':'Original <b>literal</b> quote.','revision':1},show_quote=True)
    widget.navigator.navigate = jumps.append
    widget.show()
    try:
        wait_for(lambda:bool(widget.projection) and not widget.hydrator.runner.busy)
        assert calls[0] != threading.get_ident()
        assert widget.status.text() == 'Unreviewed'
        assert widget.findChildren(type(widget.status))[0].textFormat() == Qt.TextFormat.PlainText
        widget.jump()
        assert jumps == ['a']
        ctx.artifact_service.db.set_artifact_review_state('a','rejected')
        ctx.bus.intelligence_state_changed.emit(IntelligenceEvent.ARTIFACT_REVIEWED,
            ArtifactReviewPayload(artifact_id='a',source_id='s',revision=2))
        wait_for(lambda:'Rejected' in widget.status.text() and not widget.hydrator.runner.busy)
        assert widget.reference.quote == 'Original <b>literal</b> quote.'
    finally: close(widget)


def test_missing_and_project_close_disable_reference_actions(ctx):
    widget = ArtifactReferenceWidget(ctx,{'artifact_id':'missing'})
    widget.show()
    try:
        wait_for(lambda:widget.projection.get('state')=='missing' and not widget.hydrator.runner.busy)
        assert not widget.jump_button.isEnabled() and not widget.inspect_button.isEnabled()
        ctx.bus.project_clearing_started.emit(None, None)
        widget.refresh()
        assert widget._closed and not widget.projection and 'Project closed' in widget.status.text()
    finally: close(widget)


def test_deleted_reference_widget_releases_running_reader(ctx):
    started, release = threading.Event(), threading.Event()
    original = ctx.artifact_service.resolve_references
    def resolve(references, **kwargs):
        started.set()
        release.wait(3)
        return original(references, **kwargs)
    ctx.artifact_service.resolve_references=resolve
    widget=ArtifactReferenceWidget(ctx,{'artifact_id':'a'})
    widget.show()
    wait_for(started.is_set)
    worker=widget.hydrator.runner._workers[0]
    widget.deleteLater()
    APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    release.set()
    wait_for(lambda:not shiboken6.isValid(worker) or not worker.isRunning())
    APP.processEvents()


def test_chat_and_search_cards_share_reference_component_and_keep_literal_quote(ctx):
    metadata={'artifact_id':'a','source_id':'s','revision':1}
    message=ChatMessageWidget('Agent',theme={},app_context=ctx)
    bubble=message.add_bubble('same.pdf','Original <b>literal</b> quote.','Note',metadata)
    card=ReusableCitationCard('same.pdf','<img src=x>',0.7,metadata,theme={},app_context=ctx)
    message.show()
    card.show()
    try:
        for item in (bubble.reference_widget,card.reference_widget):
            wait_for(lambda:bool(item.projection) and not item.hydrator.runner.busy)
        assert bubble.reference_widget.reference.artifact_id=='a'
        assert card.reference_widget.reference.quote=='<img src=x>'
        assert '&lt;img' in card.lbl_text.text()
        assert not bubble.btn_jump.isVisible() and not card.btn_jump.isVisible()
        assert BaseTab._source_meta_for_citation(SimpleNamespace(project_manager=None),metadata)['artifact_id']=='a'
    finally:
        close(message)
        close(card)


def test_workspace_reference_dialog_uses_same_reader_then_navigates_once(ctx):
    dialog=ArtifactReferenceDialog(ctx,{'artifact_id':'a','quote':'saved snapshot'})
    jumps=[]
    dialog.reference.navigator.navigate=jumps.append
    dialog.show()
    try:
        wait_for(lambda:bool(jumps) and not dialog.reference.hydrator.runner.busy)
        assert jumps==['a']
        dialog.reference.refresh()
        wait_for(lambda:not dialog.reference.hydrator.runner.busy)
        assert jumps==['a']
        assert dialog.reference.reference.quote=='saved snapshot'
    finally: close(dialog)


def test_plugin_question_mark_and_f1_use_owned_field_topic(ctx):
    plugin=_PluginIntelligenceNamespace(SimpleNamespace(artifact_service=ctx.artifact_service,
        help_service=ctx.help_service),'example',[],[])
    kind=plugin.register_artifact_type('result',{'review_fields':[{'path':'metadata.stance','label':'Stance',
        'kind':'choice','choices':['for','against'],'description':'How the passage positions the proposal.'}]})
    form=ArtifactForm(ctx,{'artifact_type':kind,'metadata':{'stance':'for'}})
    seen=[]
    ctx.bus.help_action_requested.connect(lambda intent,payload:seen.append(payload.topic_id))
    form.show()
    try:
        spec=form.specs[-1]
        button=next(button for button in form.findChildren(QPushButton) if button.accessibleName()=='Explain Stance')
        button.click()
        assert seen==[spec.help_topic]
        assert form.controls['metadata.stance'].property('artifact_field_help_topic')==spec.help_topic
        assert form.controls['metadata.stance'].whatsThis()==spec.description
    finally:
        form.close()
        form.deleteLater()
        cleanup(plugin)


def test_reference_actions_have_key_specs():
    identities={spec.action_id for spec in build_builtin_key_specs()}
    assert {'intelligence.reference.jump','intelligence.reference.inspect'} <= identities


def test_rag_context_uses_shared_reference_instead_of_filename_jump(ctx):
    from gui.docks.unified_research.components.rag_context_viewer import RagContextViewerDialog
    dialog=RagContextViewerDialog({'candidates':[{'artifact_id':'a','text':'Original <b>literal</b> quote.',
        'source_locator':{'page':4},'received_by_model':True}]},app_context=ctx)
    dialog.show()
    try:
        refs=dialog.findChildren(ArtifactReferenceWidget)
        assert len(refs)==1
        wait_for(lambda:bool(refs[0].projection) and not refs[0].hydrator.runner.busy)
        assert refs[0].reference.artifact_id=='a'
        assert refs[0].reference.quote=='Original <b>literal</b> quote.'
    finally: close(dialog)


def test_workspace_jump_keeps_primary_evidence_reference_and_avoids_legacy_search(ctx):
    from gui.workspace.workspace_view import WorkspaceView
    host=QWidget()
    host._ctx=ctx
    node=SimpleNamespace(node_id='workspace-node',entity_type='entity.evidence',
        entity_properties={'primary_evidence_id':'a'},quote_text=lambda:'Original <b>literal</b> quote.')
    ctx.dialog_manager=SimpleNamespace(show=lambda cls,**kwargs:captured.append(kwargs['factory']()))
    captured=[]
    WorkspaceView._jump_to_node_source(host,node)
    assert len(captured)==1 and isinstance(captured[0],ArtifactReferenceDialog)
    assert captured[0].reference.reference.artifact_id=='a'
    close(captured[0])
    host.deleteLater()


def test_project_close_suppresses_a_late_reference_result(ctx):
    started,release=threading.Event(),threading.Event()
    original=ctx.artifact_service.resolve_references
    def resolve(references, **kwargs):
        started.set()
        release.wait(3)
        return original(references, **kwargs)
    ctx.artifact_service.resolve_references=resolve
    widget=ArtifactReferenceWidget(ctx,{'artifact_id':'a'})
    widget.show()
    try:
        wait_for(started.is_set)
        ctx.bus.project_clearing_started.emit(None,None)
        release.set()
        wait_for(lambda:not widget.hydrator.runner.busy)
        assert not widget.projection and not widget.inspect_button.isEnabled()
        assert 'Project closed' in widget.status.text()
    finally:
        release.set()
        close(widget)


def test_long_scroll_history_hydrates_only_cards_in_view_and_uses_one_worker(ctx):
    calls = []
    original = ctx.artifact_service.resolve_references
    def resolve(references, **kwargs):
        calls.append((len(references), threading.get_ident()))
        return original(references, **kwargs)
    ctx.artifact_service.resolve_references = resolve
    area, content = QScrollArea(), QWidget()
    area.setWidgetResizable(True)
    layout = QVBoxLayout(content)
    cards = []
    for index in range(180):
        card = ArtifactReferenceWidget(ctx, {'artifact_id': 'a', 'quote': f'Snapshot {index}'}, content)
        card.setFixedHeight(180)
        layout.addWidget(card)
        cards.append(card)
    area.setWidget(content)
    area.resize(650, 550)
    area.show()
    coordinator = cards[0].hydrator
    try:
        wait_for(lambda: cards[0]._loaded and not coordinator.runner.busy)
        assert len({id(card.hydrator) for card in cards}) == 1
        assert cards[90].isVisible() and not cards[90]._loaded
        assert sum(card._loaded for card in cards) < 10
        assert sum(size for size, _ in calls) < 10
        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
        wait_for(lambda: cards[-1]._loaded and not coordinator.runner.busy)
        assert not cards[90]._loaded and cards[-1].projection
        assert sum(size for size, _ in calls) < 20
        assert all(thread != threading.get_ident() for _, thread in calls)
        assert coordinator.cache_bytes <= 2 * 1024 * 1024 and len(coordinator.cache) <= 128
        assert coordinator.runner.result is None
    finally:
        close(area)


def test_identical_cards_share_cache_and_refresh_on_review_rename_and_removal(ctx):
    calls = []
    source = {'id': 's', 'path': '/a/paper.pdf', 'title': 'Original title', 'state': {}}
    ctx.project_manager.get_source_records = lambda identities: {'s': source}
    original = ctx.artifact_service.resolve_references
    def resolve(references, **kwargs):
        calls.append(len(references))
        return original(references, **kwargs)
    ctx.artifact_service.resolve_references = resolve
    host = QWidget()
    layout = QVBoxLayout(host)
    cards = [ArtifactReferenceWidget(ctx, {'artifact_id': 'a', 'quote': 'Original'}, host) for _ in range(2)]
    for card in cards: layout.addWidget(card)
    host.show()
    try:
        wait_for(lambda: all(card._loaded for card in cards) and not cards[0].hydrator.runner.busy)
        assert sum(calls) == 1
        later = ArtifactReferenceWidget(ctx, {'artifact_id': 'a', 'quote': 'Original'}, host)
        layout.addWidget(later)
        wait_for(lambda: later._loaded)
        assert sum(calls) == 1
        ctx.artifact_service.db.set_artifact_review_state('a', 'rejected')
        ctx.bus.intelligence_state_changed.emit(IntelligenceEvent.ARTIFACT_REVIEWED, ArtifactReviewPayload(artifact_id='a'))
        jumps = []
        cards[0].navigator.navigate = jumps.append
        cards[0].jump()
        assert not jumps  # Generation guard applies before the deferred repaint.
        assert not cards[0].inspect_button.isEnabled()
        wait_for(lambda: all('Rejected' in card.status.text() for card in [*cards, later]))
        source['title'] = 'Renamed title'
        ctx.bus.source_renamed.emit(None, None)
        wait_for(lambda: 'Renamed title' in cards[0].source.text())
        source['state']['is_removed'] = True
        ctx.bus.source_removed.emit(None, None)
        wait_for(lambda: 'Source removed' in later.status.text())
        assert not later.jump_button.isEnabled() and cards[0].reference.quote == 'Original'
    finally:
        close(host)


def test_reopen_connection_discards_inflight_result_and_reloads_cache(ctx):
    started, release = threading.Event(), threading.Event()
    calls = []
    original = ctx.artifact_service.resolve_references
    def resolve(references, **kwargs):
        result = original(references, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            started.set()
            release.wait(3)
        return result
    ctx.artifact_service.resolve_references = resolve
    card = ArtifactReferenceWidget(ctx, {'artifact_id': 'a', 'quote': 'Original'})
    card.show()
    old = ctx.project_manager._conn
    try:
        wait_for(started.is_set)
        ctx.project_manager._conn = sqlite3.connect(':memory:', check_same_thread=False)
        ctx.artifact_service.db.init_tables()
        ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id='a', source_id='s',
            artifact_type='sentence', exact_text='A new source passage.', review_state='verified'))
        release.set()
        wait_for(lambda: card.projection.get('state') == 'verified' and not card.hydrator.runner.busy)
        assert len(calls) == 2 and 'differs' in card.status.text()
        assert card.reference.quote == 'Original'
    finally:
        release.set()
        close(card)
        old.close()


def test_snapshot_cache_does_not_conflate_quotes_and_is_bounded(ctx, monkeypatch):
    import gui.components.reference_hydrator as hydration
    monkeypatch.setattr(hydration, 'CACHE_ENTRIES', 2)
    host = QWidget()
    layout = QVBoxLayout(host)
    cards = [ArtifactReferenceWidget(ctx, {'artifact_id': 'a', 'quote': text}, host)
             for text in ('Original', 'Different', 'Third')]
    for card in cards: layout.addWidget(card)
    host.show()
    try:
        wait_for(lambda: all(card._loaded for card in cards) and not cards[0].hydrator.runner.busy)
        assert 'differs' not in cards[0].status.text() and 'differs' in cards[1].status.text()
        assert len(cards[0].hydrator.cache) == 2
        assert all('exact_text' not in card.projection['row'] for card in cards)
        assert all('reference' not in card.projection for card in cards)
    finally:
        close(host)


def test_hidden_standalone_reference_rechecks_state_when_shown(ctx):
    card = ArtifactReferenceWidget(ctx, {'artifact_id': 'a', 'quote': 'Original'})
    card.show()
    try:
        wait_for(lambda: card._loaded and not card.hydrator.runner.busy)
        card.hide()
        ctx.artifact_service.db.set_artifact_review_state('a', 'rejected')
        ctx.bus.intelligence_state_changed.emit(IntelligenceEvent.ARTIFACT_REVIEWED, ArtifactReviewPayload(artifact_id='a'))
        wait_for(lambda: not card.hydrator.timer.isActive() and not card.hydrator.scan_timer.isActive())
        card.show()
        wait_for(lambda: 'Rejected' in card.status.text() and not card.hydrator.runner.busy)
    finally:
        close(card)
