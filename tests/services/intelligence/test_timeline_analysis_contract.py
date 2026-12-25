"""Analysis and browsing share contextual filtering, evidence and continuations."""
from core.models.intelligence_models import ArtifactRecord,ArtifactQuery,SourceScope
from core.services.intelligence.deterministic_graph_analysis_service import DeterministicGraphAnalysisService
from .test_artifact_browsing import service
from .test_event_projection import event


def test_timeline_analysis_reuses_event_query_and_excludes_citations(service):
    event(service)
    event(service,'reference','Smith wrote in 2020.','2020',eligible=False,mention_names=())
    graph=DeterministicGraphAnalysisService(service.project_manager,service)
    result=graph.run(mode_id='timeline',source_ids=['s1'],params={'event_filters':{'expression_text':'Alice AND Bob'}},persist=False)
    assert [row['artifact_id'] for row in result.output['timeline']]==['date:a']
    node=result.output['entities'][0]
    assert node['artifact_ref']['artifact_id']=='sentence:a' and node['exact_text']=='In 2018 Alice met Bob.'
    assert result.model_usage['call_count']==0 and result.result_kind=='timeline'


def test_timeline_analysis_limit_is_explicit_and_continuation_reaches_every_event(service):
    for index in range(9): event(service,str(index))
    graph=DeterministicGraphAnalysisService(service.project_manager,service)
    params={'artifact_limit':4}
    first=graph.run(mode_id='timeline',params=params,persist=False).output
    second=graph.run(mode_id='timeline',params={**params,'event_cursor':first['event_next_cursor']},persist=False).output
    third=graph.run(mode_id='timeline',params={**params,'event_cursor':second['event_next_cursor']},persist=False).output
    assert [len(page['timeline']) for page in (first,second,third)]==[4,4,1]
    assert len({row['artifact_id'] for page in (first,second,third) for row in page['timeline']})==9


def test_transcript_events_keep_segment_identity_and_proximity(service):
    segment='In 2018 Alice spoke.'
    service.db.upsert_artifacts([
        ArtifactRecord(artifact_id='segment',source_id='video',source_type='video',artifact_type='transcript_segment',
            exact_text=segment,locator={'start':12.5,'end':18.0}),
        ArtifactRecord(artifact_id='date:video',source_id='video',source_type='video',artifact_type='date_mention',
            exact_text=segment,normalized_text='2018',parent_artifact_id='segment',
            locator={'char_start':3,'char_end':7,'start':12.5,'end':18.0},
            metadata={'timeline_eligible':True,'context_role':'event','normalized_date':'2018','exact_text':'2018'}),
        ArtifactRecord(artifact_id='alice',artifact_type='entity',exact_text='Alice'),
        ArtifactRecord(artifact_id='video-mention',source_id='video',artifact_type='entity_mention',parent_artifact_id='alice',
            exact_text='Alice',locator={'char_start':8,'char_end':13},metadata={'evidence_artifact_id':'segment'})])
    query=ArtifactQuery(source_scope=SourceScope(source_ids=['video']))
    page=service.query_timeline(query,{'association':'word_window','window_words':0,'expression_text':'Alice'})
    assert page['items'][0]['context_artifact_id']=='segment'
    assert page['artifacts'][0]['source_type']=='video'


def test_personal_inclusion_and_interval_semantic_edit_keep_diagnostic_truth(service):
    identity=event(service,eligible=False)
    assert not service.query_timeline()['items']
    row=service.query_timeline(filters={'included_artifact_ids':[identity]})['items'][0]
    assert row['personally_included'] and not row['event_candidate']
    service.execute_review_command(identity,'save',changes={'metadata':{'event_date_end':'2020','normalized_date':'2018','precision':'range'}})
    assert service.query_timeline(filters={'included_artifact_ids':[identity],'date_from':'2019'})['items'][0]['date_end']=='2020-12-31'


def test_ocr_like_raw_text_mismatch_does_not_prove_negative_proximity(service):
    event(service)
    block=service.db.get_artifact('block:a')
    service.db._conn.execute('UPDATE intelligence_artifacts SET exact_text=? WHERE artifact_id=?',
        (block['exact_text'].replace('2018','201B'),'block:a'))
    assert not service.query_timeline(filters={'expression_text':'NOT Bob','association':'word_window','window_words':0})['items']


def test_analysis_preparation_uses_registered_document_and_media_dependencies(service):
    from types import SimpleNamespace
    from core.registries.intelligence_stage_registry import IntelligenceStageRegistry,builtin_stage_specs
    from core.services.intelligence.processing_policy_service import ProcessingPolicyService
    from core.services.intelligence.source_intelligence_service import SourceIntelligenceService
    registry=IntelligenceStageRegistry()
    for spec in builtin_stage_specs(): registry.register(spec)
    sources=[{'id':'s1','path':'/document.pdf','source_type':'pdf'}, {'id':'video','path':'/video.mp4','source_type':'video'}]
    service.project_manager.list_sources=lambda **_:sources
    calls=[]
    def prepare(identity,stage,**_):
        calls.append((identity,stage)); return {'source_id':identity,'stage':stage,'status':'complete'}
    scheduler=SimpleNamespace(stage_registry=registry,policy_service=ProcessingPolicyService(),
        is_stage_current=lambda *args:False,run_stage_inline=prepare)
    facade=SourceIntelligenceService(project_manager=service.project_manager,artifact_service=service,scheduler=scheduler)
    result=facade.ensure_analysis_artifacts(['s1','video'],stages=['dates'])
    assert result['status']=='complete'
    assert [stage for identity,stage in calls if identity=='s1']==['source_registered','parsed_blocks','sections','dates']
    assert [stage for identity,stage in calls if identity=='video']==['source_registered','transcript','dates']


def test_personal_event_id_review_offers_only_confirmed_same_source_correspondence(service):
    old=event(service,'old'); current=event(service,'current'); foreign=event(service,'foreign',source='s2')
    service.db.record_artifact_alias(old,current,'migrated','Confirmed occurrence')
    service.db.record_artifact_alias(current,foreign,'needs_review','Ambiguous cross-source proposal')
    filters={'excluded_artifact_ids':[old,'missing']}
    pending=service.check_projection_ids(filters)
    assert not pending['replacements'] and set(pending['unresolved_ids'])=={old,'missing'}
    service.db._conn.execute('DELETE FROM intelligence_artifact_aliases WHERE old_artifact_id=?',(current,))
    checked=service.check_projection_ids(filters)
    assert checked['replacements']=={old:current} and checked['unresolved_ids']==['missing']
    assert checked['filters']['excluded_artifact_ids']==('date:old','missing')
