"""Real worker/dialog completion paths for events, networks and the paged Inbox."""
import threading
from shiboken6 import isValid
from types import SimpleNamespace
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QWidget
from core.events.event_bus import EventBus
from core.services.intelligence.reference_note_service import ReferenceNoteService
from gui.components.dialogs.event_details_dialog import open_event_details
from gui.components.dialogs.workspace_inbox_dialog import WorkspaceInboxDialog
from gui.docks.intelligence_dock import IntelligenceDockWidget
from tests.gui.components.test_intelligence_browsing_gui import ctx,APP,wait_for,choose,settled
from tests.gui.components.test_event_timeline_gui import close
from tests.services.intelligence.test_entity_network_projection import link
from tests.services.intelligence.test_reference_notes import service as pdf_service
from tests.services.intelligence.test_workspace_inbox import setup


def test_network_dock_draws_bounded_page_focuses_and_saves_perspectives(ctx):
    link(ctx.artifact_service,'affiliated_with',accepted=True)
    dock=IntelligenceDockWidget(ctx); dock.resize(1000,900); dock.show()
    try:
        choose(dock,'network')
        panel=dock._panels['network']; controls=panel.network_filters; saved=panel.perspectives
        assert panel.tree.topLevelItemCount()==1 and panel.network_diagram.scene().items()
        assert 'Accepted relationship' in panel.tree.topLevelItem(0).text(3)
        panel.tree.setCurrentIndex(panel.tree.model().index(0,0)); controls.expand_source()
        wait_for(lambda:settled(dock))
        assert dock._last_snapshot['focus_entity_id']=='person:Alice'
        wait_for(lambda:not saved.reader.busy)
        saved.name.setText('Alice personal network'); saved.save_scope.setChecked(True); saved.save_view()
        wait_for(lambda:not saved.writer.busy and bool(saved.active_view))
        saved.hide_selected(); wait_for(lambda:settled(dock))
        assert not dock._last_snapshot['network']
        saved.restore_selected(); wait_for(lambda:settled(dock))
        assert dock._last_snapshot['network']
        dock.grab().save('/tmp/phase7-network.png')
    finally:
        close(dock)


def configure_pdf_context(ctx,service):
    ctx.project_manager,ctx.artifact_service,ctx.reference_note_service=service.project_manager,service.artifacts,service
    ctx.project_manager.bus=ctx.bus
    return ctx


def test_event_dialog_uses_typed_fields_and_persists_user_summary_with_pdf_quote(ctx,pdf_service):
    ctx=configure_pdf_context(ctx,pdf_service)
    row=pdf_service.db.get_artifact('passage')
    dialog=open_event_details(ctx,row,create=True,parent=ctx.window)
    dialog.show()
    try:
        wait_for(lambda:not dialog.runner.busy and bool(dialog.snapshot))
        dialog.summary.setPlainText('A new electoral system was adopted.')
        dialog.date.setText('2018'); dialog.date_end.setText('2019'); dialog.certainty.setCurrentText('likely')
        dialog.save()
        wait_for(lambda:not dialog.runner.busy)
        event=pdf_service.db.list_artifacts(artifact_type='date_mention')[0]
        assert event['metadata']['event_summary']=='A new electoral system was adopted.'
        assert event['exact_text']==row['exact_text']
    finally:
        hydrator=getattr(ctx,'reference_hydrator',None)
        if hydrator:
            hydrator.close_project(); wait_for(lambda:not hydrator.runner.busy)
        if isValid(dialog): dialog.close()
        APP.processEvents()


class FakeWorkspace(QWidget):
    def __init__(self):
        super().__init__(); self.current_workspace_id=1; self.nodes={}; self.imports=[]; self.undos=0
    def save_state_for_undo(self): self.undos+=1
    def mapToScene(self,point): return QPointF(point)
    def viewport(self): return self
    def add_node_from_annotation(self,data,**kwargs):
        self.imports.append(data); self.nodes[data['id']]=SimpleNamespace(node_id=data['id'],highlight_id=data['id'])
    def update_scene_bounds(self): pass


def test_inbox_dialog_reads_off_qt_and_imports_one_page_without_global_scans(ctx,pdf_service):
    from tests.services.intelligence.test_reference_notes import save
    configure_pdf_context(ctx,pdf_service); setup(pdf_service)
    for i in range(28): save(pdf_service,body=f'Note {i}')
    threads=[]; original=pdf_service.query_workspace_inbox
    def query(**kwargs): threads.append(threading.get_ident()); return original(**kwargs)
    pdf_service.query_workspace_inbox=query
    view=FakeWorkspace(); dialog=WorkspaceInboxDialog(ctx,view).configure(view); dialog.show()
    try:
        wait_for(lambda:not dialog.reader.busy and bool(dialog.snapshot))
        assert dialog.collection.model.rowCount()==25 and dialog.collection.pager.next.isEnabled()
        assert threads and all(identity!=threading.get_ident() for identity in threads)
        dialog.collection.view.setCurrentIndex(dialog.collection.model.index(0))
        dialog.add_selected()
        wait_for(lambda:not dialog.reader.busy and len(view.imports)==1)
        assert view.undos==1 and dialog.collection.model.rowCount()<=25
        assert view.imports[0]['content'].startswith('Note ')
        view.current_workspace_id=2; dialog.refresh()
        assert 'workspace changed' in dialog.collection.status.text()
    finally:
        dialog.close(); wait_for(lambda:not dialog.reader.busy); view.close()


def test_inbox_add_all_remaining_imports_every_note_once_and_counts_down(ctx,pdf_service):
    from tests.services.intelligence.test_reference_notes import save
    configure_pdf_context(ctx,pdf_service); setup(pdf_service)
    for i in range(28): save(pdf_service,body=f'Note {i}')
    view=FakeWorkspace(); dialog=WorkspaceInboxDialog(ctx,view).configure(view); dialog.show()
    try:
        wait_for(lambda:not dialog.reader.busy and '28' in dialog.count_label.text())
        assert '≥ 28 notes not on this board · 0 already added' in dialog.count_label.text()
        dialog.toggle_add_all()
        wait_for(lambda:not dialog._add_all and not dialog.reader.busy)
        assert len(view.imports)==28 and len({row['id'] for row in view.imports})==28
        assert 'Done. 28 added.' in dialog.collection.status.text()
        dialog.refresh()
        wait_for(lambda:not dialog.reader.busy and '28 already added' in dialog.count_label.text())
        assert dialog.count_label.text().startswith('≥ 0 notes')
    finally:
        dialog.close(); wait_for(lambda:not dialog.reader.busy); view.close()
