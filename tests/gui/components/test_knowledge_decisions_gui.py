"""Real background decisions, shared queue cycling, typed controls and modeless ownership."""
import sqlite3
import threading
from types import SimpleNamespace
import pytest
from PySide6.QtCore import QEventLoop, QTimer, QEvent
from PySide6.QtWidgets import QApplication, QWidget
from core.db.intelligence_db import IntelligenceDB
from core.events.event_bus import EventBus
from core.events.domains.intelligence_events import IntelligenceIntent, ReviewDecisionPayload
from core.help.ui_target_registry import UITargetRegistry
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService
from gui.components.knowledge_decision_panel import KnowledgeDecisionPanel
from gui.components.dialogs.intelligence_review_dialog import IntelligenceReviewDialog
from gui.managers.dialog_manager import DialogManager
from gui.managers.knowledge_review_controller import KnowledgeReviewController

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
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(':memory:',check_same_thread=False),db_lock=threading.RLock(),
        get_metadata=lambda key,default=None:metadata.get(key,default),set_metadata=lambda key,value:metadata.__setitem__(key,value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    bus = EventBus()
    pm.bus = bus
    service = ArtifactService(pm)
    context = SimpleNamespace(project_manager=pm,artifact_service=service,bus=bus,
        intelligence_review_registry=service.review_registry,help_service=SimpleNamespace(ui_target_registry=UITargetRegistry()))
    yield context
    APP.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    pm._conn.close()


def publish(ctx, identity, kind='entity', **kwargs):
    fields = dict(source_id='s',exact_text=identity,metadata={'entity_type':'PERSON'},normalized_key=identity)
    fields.update(kwargs)
    ctx.artifact_service.db.upsert_artifact(ArtifactRecord(artifact_id=identity,artifact_type=kind,**fields))


def settle(panel):
    wait_for(lambda:not panel.runner.busy and not panel.timer.isActive())


def close_panel(panel):
    panel.shutdown()
    wait_for(lambda:not panel.runner.busy)
    panel.close()
    panel.deleteLater()


def test_entity_preview_confirms_off_thread_and_context_cannot_be_edited(ctx):
    for identity in ('a','b'): publish(ctx,identity)
    publish(ctx,'m','entity_mention',parent_artifact_id='a')
    threads = []
    original = ctx.artifact_service.execute_review_command
    def execute(*args,**kwargs):
        threads.append(threading.get_ident())
        return original(*args,**kwargs)
    ctx.artifact_service.execute_review_command = execute
    panel = KnowledgeDecisionPanel(ctx)
    panel.show()
    try:
        panel.configure('a','entity_merge',{'target_id':'b'})
        wait_for(lambda:panel.preview and not panel.runner.busy)
        assert 'Affected mentions: 1' in panel.status.text()
        panel.source.reset()
        assert panel.source._strict_read_only and panel.source.form is None
        panel.source.reject_artifact()
        assert ctx.artifact_service.db.get_artifact('a')['review_state']=='unreviewed'
        assert 'read-only' in panel.source.status.text()
        panel.confirm()
        wait_for(lambda:panel.receipt and not panel.runner.busy)
        assert threads and threads[0]!=threading.get_ident()
        assert ctx.artifact_service.db.get_artifact('m')['parent_artifact_id']=='b'
        panel.undo()
        settle(panel)
        assert ctx.artifact_service.db.get_artifact('m')['parent_artifact_id']=='a'
    finally:
        close_panel(panel)


def test_split_name_is_typed_and_requires_preview(ctx):
    publish(ctx,'a')
    publish(ctx,'m','entity_mention',parent_artifact_id='a')
    panel = KnowledgeDecisionPanel(ctx)
    panel.show()
    try:
        panel.configure('a','entity_split',{'mention_ids':['m']})
        assert not panel.preview
        panel.name.setText('New person')
        wait_for(lambda:panel.preview and not panel.runner.busy)
        panel.confirm()
        wait_for(lambda:panel.receipt and not panel.runner.busy)
        parent = ctx.artifact_service.db.get_artifact('m')['parent_artifact_id']
        assert parent!='a' and ctx.artifact_service.db.get_artifact(parent)['exact_text']=='New person'
    finally:
        close_panel(panel)


def test_migration_requires_correspondence_then_queue_advances_and_undoes(ctx):
    publish(ctx,'old','sentence',review_state='corrected',status='stale',metadata={'class_label':'claim','migration_conflict':{'reason':'changed'}})
    publish(ctx,'new','sentence',metadata={'class_label':'unknown'})
    dialog = IntelligenceReviewDialog(ctx)
    dialog.show()
    dialog.queue.setCurrentIndex(dialog.queue.findData('migration'))
    try:
        wait_for(lambda:dialog._special and not dialog.decision.runner.busy and dialog.decision.candidates.findData('new')>=0)
        panel = dialog.decision
        panel.candidates.setCurrentIndex(panel.candidates.findData('new'))
        wait_for(lambda:panel.preview and not panel.runner.busy)
        assert not panel.actions['confirm'].isEnabled()
        panel.confirm()
        assert ctx.artifact_service.db.get_artifact('new')['metadata']['class_label']=='unknown'
        panel.discard()
        wait_for(lambda:not panel.runner.busy and not panel.has_changes)
        panel.candidates.setCurrentIndex(panel.candidates.findData('new'))
        wait_for(lambda:panel.preview and not panel.runner.busy)
        panel.correspondence.setChecked(True)
        panel.confirm()
        wait_for(lambda:not dialog.runner.busy and not panel.runner.busy and '0 remaining' in dialog.progress.text())
        assert ctx.artifact_service.db.get_artifact('new')['metadata']['class_label']=='claim'
        dialog.undo()
        wait_for(lambda:not dialog.runner.busy and '1 remaining' in dialog.progress.text())
        assert ctx.artifact_service.db.get_artifact('new')['metadata']['class_label']=='unknown'
    finally:
        dialog.close()
        wait_for(lambda:not dialog.runner.busy and not dialog.decision.runner.busy)
        dialog.deleteLater()


def test_relation_queue_shows_distinct_evidence_and_rejects_then_undoes(ctx):
    for identity in ('a','b','proof'): publish(ctx,identity,'sentence',metadata={})
    ctx.artifact_service.link_artifacts('a','b','supports',evidence_artifact_ids=['proof'],created_by='model')
    dialog = IntelligenceReviewDialog(ctx)
    dialog.show()
    dialog.queue.setCurrentIndex(dialog.queue.findData('relations'))
    try:
        wait_for(lambda:dialog._special and dialog.decision.preview and not dialog.decision.runner.busy)
        assert dialog.decision.source.row['artifact_id']=='a'
        assert dialog.decision.target.row['artifact_id']=='b'
        assert dialog.decision.evidence.row['artifact_id']=='proof'
        dialog.decision.reject()
        wait_for(lambda:not dialog.runner.busy and not dialog.decision.runner.busy and '0 remaining' in dialog.progress.text())
        dialog.undo()
        wait_for(lambda:not dialog.runner.busy and '1 remaining' in dialog.progress.text())
    finally:
        dialog.close()
        wait_for(lambda:not dialog.runner.busy and not dialog.decision.runner.busy)
        dialog.deleteLater()


def test_intent_opens_managed_dialog_and_project_close_stops_its_readers(ctx):
    for identity in ('a','b'): publish(ctx,identity)
    parent = QWidget()
    parent.show()
    manager = DialogManager(parent,parent=parent)
    ctx.dialog_manager = manager
    controller = KnowledgeReviewController(ctx,parent)
    ctx.bus.intelligence_action_requested.emit(IntelligenceIntent.REVIEW_DECISION,ReviewDecisionPayload('a','entity_merge',{'target_id':'b'}))
    wait_for(lambda:bool(parent.findChildren(KnowledgeDecisionPanel)))
    panel = parent.findChildren(KnowledgeDecisionPanel)[0]
    wait_for(lambda:panel.preview and not panel.runner.busy)
    ctx.bus.project_clearing_started.emit(None,None)
    wait_for(lambda:panel._closing and not panel.runner.busy)
    manager.close_all()
    parent.close()
    parent.deleteLater()


def test_complete_occurrence_browser_can_request_split_beyond_preview_and_refresh(ctx):
    from PySide6.QtCore import QItemSelectionModel, Qt
    from gui.components.dialogs.artifact_occurrence_dialog import ArtifactOccurrenceDialog
    publish(ctx,'a')
    for index in range(127): publish(ctx,f'm{index:03}','entity_mention',parent_artifact_id='a')
    requests = []
    ctx.bus.intelligence_action_requested.connect(lambda intent,payload:requests.append(payload))
    dialog = ArtifactOccurrenceDialog(ctx)
    dialog.show()
    dialog.configure('a','s')
    try:
        wait_for(lambda:not dialog.runner.busy and bool(dialog.pager.next_cursor))
        dialog.pager.next_page()
        wait_for(lambda:not dialog.runner.busy and dialog.tree.topLevelItemCount()==27)
        index = dialog.tree.model().index(0,0)
        dialog.tree.selectionModel().select(index,QItemSelectionModel.SelectionFlag.Select|QItemSelectionModel.SelectionFlag.Rows)
        dialog.split_selected()
        assert requests and requests[-1].command=='entity_split'
        assert requests[-1].values['mention_ids']==[index.data(Qt.ItemDataRole.UserRole)['artifact_id']]
        ctx.artifact_service.execute_review_command('a','entity_split',payload={'mention_ids':requests[-1].values['mention_ids'],'display_name':'Specific person'})
        wait_for(lambda:not dialog.runner.busy and dialog.tree.topLevelItemCount()==100)
        assert dialog.pager.cursor==''  # knowledge edit invalidated the occurrence cursor
    finally:
        dialog.close()
        wait_for(lambda:not dialog.runner.busy and not dialog.inspector.runner.busy)
        dialog.deleteLater()
