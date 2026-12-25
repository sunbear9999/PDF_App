"""Real dock/worker, saved perspectives and recorded PDF anchor acceptance."""
import threading
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible

from core.models.intelligence_models import ArtifactRecord
from gui.docks.intelligence_dock import IntelligenceDockWidget
from gui.components.event_timeline_view import TimelineDateDelegate
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.artifact_tree import ArtifactTreeView
from tests.gui.components.test_intelligence_browsing_gui import ctx,APP,wait_for,choose,settled
from tests.services.intelligence.test_event_projection import event
from tests.services.intelligence.test_reference_notes import service as pdf_service


def close(dock):
    panel=dock._panels.get('timeline')
    runners=[dock.browser_state.reader,dock.browser_state.writer,
        *[inspector.runner for _,inspector in dock._rows.values()]]
    if panel is not None:
        runners.extend([
            panel.timeline_filters.finder, panel.perspectives.reader,
            panel.perspectives.writer,
        ])
    dock.close()
    wait_for(lambda:dock._refresh_worker is None and all(not runner.busy for runner in runners))
    dock.deleteLater(); APP.processEvents()


def test_timeline_uses_workers_has_contextual_rail_and_saved_exclusions_survive_reopen(ctx):
    service=ctx.artifact_service
    event(service,'a',source='a')
    event(service,'b','In 2019 Carol arrived.','2019',source='a',mention_names=('Carol',))
    threads=[]
    original=service.query_timeline
    def query(*args,**kwargs):
        threads.append(threading.get_ident()); return original(*args,**kwargs)
    service.query_timeline=query
    dock=IntelligenceDockWidget(ctx); dock.resize(1000,900); dock.show()
    try:
        choose(dock,'timeline')
        panel=dock._panels['timeline']; controls=panel.timeline_filters; saved=panel.perspectives
        assert isinstance(panel.tree.itemDelegateForColumn(0),TimelineDateDelegate)
        assert panel.tree.topLevelItemCount()==2 and not panel.timeline_body.isVisible()
        assert '2018' in panel.tree.topLevelItem(0).text(0)
        assert 'Alice' in panel.tree.topLevelItem(0).text(1)
        assert threads and all(identity!=threading.get_ident() for identity in threads)
        panel.filter_toggle.click()
        assert panel.timeline_body.isVisible()
        controls.expression.setText('Alice OR Carol'); assert controls.apply()
        wait_for(lambda:settled(dock))
        panel.tree.setCurrentIndex(panel.tree.model().index(0,0))
        wait_for(lambda:not panel.inspector.runner.busy)
        saved.hide_selected(); wait_for(lambda:settled(dock))
        assert panel.tree.topLevelItemCount()==1
        assert service.db.get_artifact('date:a')['review_state']=='unreviewed'
        wait_for(lambda:not saved.reader.busy)
        saved.name.setText('People to investigate'); saved.save_view()
        wait_for(lambda:not saved.writer.busy and bool(saved.active_view))
        assert len(service.get_projection_views()['views'])==1
        controls.date_from.setText('2018-02-30')
        assert not controls.apply() and 'valid calendar' in controls.status.text()
        controls.date_from.clear()
        dock.grab().save('/tmp/phase7-timeline-expanded.png')
    finally:
        close(dock)
    reopened=IntelligenceDockWidget(ctx); reopened.resize(1000,900); reopened.show()
    try:
        choose(reopened,'timeline')
        panel=reopened._panels['timeline']; saved=panel.perspectives
        wait_for(lambda:not saved.reader.busy and saved.views.count()==2)
        saved.views.setCurrentIndex(1); saved.load_view()
        wait_for(lambda:settled(reopened))
        assert panel.tree.topLevelItemCount()==1
        assert panel.tree.topLevelItem(0).data(0,Qt.ItemDataRole.UserRole)['artifact_id']=='date:b'
        assert QAccessible.queryAccessibleInterface(panel.timeline_filters.expression).text(QAccessible.Text.Name)
        panel.filter_toggle.setChecked(False)
        reopened.grab().save('/tmp/phase7-timeline.png')
    finally:
        close(reopened)


def test_entity_selector_pages_and_uses_bound_identities(ctx):
    for index in range(25):
        name=f'Person{index:02}'
        event(ctx.artifact_service,f'{index:02}',f'In 2018 {name} arrived.','2018',source='a',mention_names=(name,))
    dock=IntelligenceDockWidget(ctx); dock.show()
    try:
        choose(dock,'timeline')
        controls=dock._panels['timeline'].timeline_filters
        controls.entity_search.setText('Person'); controls.find_entity()
        wait_for(lambda:not controls.finder.busy and controls.entity_choices.count()==20)
        controls.entity_pager.next.click()
        wait_for(lambda:not controls.finder.busy and controls.entity_choices.count()==5)
        identity=controls.entity_choices.currentData()
        controls.add_entity(); assert identity in controls.bindings.values()
        assert controls.apply(); wait_for(lambda:settled(dock))
        events=dock._last_snapshot['timeline']
        assert len(events)==1 and events[0]['participants'][0]['entity_id']==identity
    finally:
        close(dock)


def test_close_discards_an_inflight_projection_without_overwriting_other_work(ctx):
    event(ctx.artifact_service,source='a')
    entered,release=threading.Event(),threading.Event()
    original=ctx.artifact_service.query_timeline
    def blocked(*args,**kwargs):
        entered.set(); release.wait(3)
        return original(*args,**kwargs)
    ctx.artifact_service.query_timeline=blocked
    dock=IntelligenceDockWidget(ctx); dock.show()
    try:
        wait_for(lambda:settled(dock))
        dock.tabs.setCurrentIndex(next(i for i in range(dock.tabs.count()) if dock.tabs.widget(i).property('intelligence_view_id')=='timeline'))
        wait_for(entered.is_set)
        dock.close(); release.set()
        wait_for(lambda:dock._refresh_worker is None)
        assert dock._closing
    finally:
        release.set(); close(dock)


def test_projected_real_pdf_date_keeps_its_exact_navigation_geometry(pdf_service):
    service=pdf_service.artifacts
    source=service.project_manager.list_sources()[0]
    sentence=service.db.get_artifact('passage')
    text=sentence['exact_text']; locator=sentence['locator']
    service.db.upsert_artifact(ArtifactRecord(artifact_id='pdf-date',source_id='s',source_path=source['path'],source_type='pdf',
        artifact_type='date_mention',exact_text=text,normalized_text='2018',
        locator={**locator,'char_start':text.index('2018'),'char_end':text.index('2018')+4},
        metadata={'exact_text':'2018','normalized_date':'2018','timeline_eligible':True,'precision':'year','context_role':'event'}))
    page=service.query_timeline()
    assert page['items'][0]['context_artifact_id']=='passage'
    target=pdf_service.anchors.resolve(page['items'][0]['artifact_id'])
    assert target.navigable and target.spans[0].rects
    assert target.spans[0].quote=='2018'


def test_external_saved_view_update_keeps_draft_but_rejects_a_stale_overwrite(ctx):
    event(ctx.artifact_service,source='a')
    service=ctx.artifact_service
    snapshot=service.get_projection_views()
    stored=service.save_projection_view(name='Original',filters={'expression_text':'Alice'},
        expected_token=snapshot['token'],expected_project=snapshot['project_identity'])
    dock=IntelligenceDockWidget(ctx); dock.show()
    try:
        choose(dock,'timeline')
        panel=dock._panels['timeline']; saved=panel.perspectives
        wait_for(lambda:not saved.reader.busy and saved.views.count()==2)
        saved.views.setCurrentIndex(1); saved.load_view(); wait_for(lambda:settled(dock))
        panel.timeline_filters.expression.setText('Bob')
        service.save_projection_view(name='External update',view_id=stored['view_id'],filters={'expression_text':'Alice AND Bob'},
            expected_token=stored['token'],expected_project=stored['project_identity'])
        saved.reload(); wait_for(lambda:not saved.reader.busy)
        saved.save_view(); wait_for(lambda:not saved.writer.busy)
        assert 'changed' in saved.status.text() and panel.timeline_filters.expression.text()=='Bob'
        assert service.get_projection_views()['views'][0]['name']=='External update'
    finally:
        close(dock)


def test_reader_shutdown_tolerates_a_previously_destroyed_application_signal(ctx):
    class DeletedSignal:
        def connect(self,_): pass
        def disconnect(self,_): raise RuntimeError('Signal source has been deleted')
    runner=ArtifactTaskRunner(SimpleNamespace(bus=SimpleNamespace(project_clearing_started=DeletedSignal())),ctx.window)
    runner.shutdown(); runner.shutdown()
    assert runner._closing and runner._closing_signal is None


def test_flat_page_sort_refresh_and_header_changes_preserve_the_selected_artifact(ctx):
    tree=ArtifactTreeView(ctx.window); tree.setHeaderLabels(['Type','Value','Source','State'])
    records=[{'artifact_id':'one'},{'artifact_id':'two'}]
    cells=[['date','Zulu','s','current'],['date','Alpha','s','current']]
    tree.set_artifact_rows(records,cells)
    tree.setCurrentIndex(tree.model().index(0,0)); tree._sort_page(1)
    assert tree.currentItem().data(0,Qt.ItemDataRole.UserRole)['artifact_id']=='one'
    tree.clear(); tree.set_artifact_rows(records,cells)
    assert tree.currentItem().data(0,Qt.ItemDataRole.UserRole)['artifact_id']=='one'
    tree.setHeaderLabels(['Kind','Context','Source','State'])
    assert tree.model().headerData(0,Qt.Orientation.Horizontal)=='Kind'
