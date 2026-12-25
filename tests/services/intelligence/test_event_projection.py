"""Phase 7 read projections consume stored extraction without changing it."""
from dataclasses import asdict,replace
import json
import pytest

from core.models.entity_expression import parse_expression,coerce_expression,evaluate_expression
from core.models.event_projection import calendar_interval
from core.models.intelligence_models import ArtifactQuery,ArtifactRecord,SourceScope
from .test_artifact_browsing import service


def entity(service,name):
    identity='person:'+name
    service.db.upsert_artifact(ArtifactRecord(artifact_id=identity,artifact_type='entity',exact_text=name,
        normalized_key=name.casefold(),metadata={'entity_type':'PERSON'}))
    return identity


def event(service,identity='a',text='In 2018 Alice met Bob.',year='2018',source='s1',eligible=True,mention_names=('Alice','Bob')):
    prefix='Earlier context. '
    raw=prefix+text
    block='block:'+identity; sentence='sentence:'+identity
    location={'block_id':block,'page':0,'char_start':len(prefix),'char_end':len(raw)}
    rows=[ArtifactRecord(artifact_id=block,source_id=source,artifact_type='block',exact_text=raw),
        ArtifactRecord(artifact_id=sentence,source_id=source,artifact_type='sentence',parent_artifact_id=block,
            storage_ref_id=identity+':s0',exact_text=text,locator=location)]
    offset=text.index(year) if year else 0
    rows.append(ArtifactRecord(artifact_id='date:'+identity,source_id=source,artifact_type='date_mention',
        exact_text=text,normalized_text=year,locator={**location,'char_start':len(prefix)+offset,'char_end':len(prefix)+offset+len(year)},
        metadata={'exact_text':year or 'previously','normalized_date':year,'timeline_eligible':eligible,
                  'context_role':'event' if eligible else 'citation','precision':'year' if len(year)==4 else 'day'}))
    for name in mention_names:
        parent='person:'+name
        if service.db.get_artifact(parent) is None: entity(service,name)
        start=text.index(name)
        rows.append(ArtifactRecord(artifact_id='mention:'+identity+':'+name,source_id=source,artifact_type='entity_mention',
            parent_artifact_id=parent,exact_text=name,locator={'block_id':block,'sentence_id':identity+':s0','char_start':start,'char_end':start+len(name)},
            metadata={'evidence_artifact_id':sentence}))
    service.db.upsert_artifacts(rows)
    return 'date:'+identity


def read_all(service,query=None,filters=None):
    query=query or ArtifactQuery(limit=3)
    output=[]; cursors=set()
    while True:
        page=service.query_timeline(query,filters)
        assert not page.get('invalidated')
        output.extend(page['items'])
        if not page['next_cursor']: return output
        assert page['next_cursor'] not in cursors
        cursors.add(page['next_cursor'])
        assert len(cursors)<100
        query=replace(query,cursor=page['next_cursor'])


def test_entity_boolean_parser_precedence_grouping_and_unknown_logic():
    expr=parse_expression('(Alice AND Bob) OR NOT "Carol Smith"',lambda name:name)
    assert evaluate_expression(expr,lambda name: name in {'Alice','Bob'}) is True
    assert evaluate_expression(parse_expression('NOT Alice',str),lambda _:None) is None
    assert evaluate_expression(parse_expression('Alice OR Bob AND Carol',str),lambda name:name=='Alice') is True
    assert asdict(coerce_expression(asdict(expr)))==asdict(expr)
    for text in ('Alice Bob','Alice AND','(Alice OR Bob','NOT '*20+'Alice','Alice OR )'):
        with pytest.raises(ValueError): parse_expression(text,str)
    with pytest.raises(ValueError): coerce_expression({'op':'not','children':[None]})


def test_contextual_candidates_and_boolean_filters_exclude_citations_in_same_sentence(service):
    event(service,text='In 2018 Alice met Bob (Jones 2020).')
    citation=service.db.get_artifact('date:a')
    service.db.upsert_artifact(ArtifactRecord(artifact_id='citation-year',source_id='s1',artifact_type='date_mention',
        exact_text=citation['exact_text'],normalized_text='2020',locator=citation['locator'],
        metadata={'timeline_eligible':False,'context_role':'citation','normalized_date':'2020','exact_text':'2020'}))
    event(service,'b','In 2019 Carol arrived.','2019',mention_names=('Carol',))
    page=service.query_timeline(filters={'expression_text':'(Alice AND Bob) OR Carol'})
    assert [item['date'] for item in page['items']]==['2018','2019']
    first=page['items'][0]
    assert first['context_artifact_id']=='sentence:a' and first['event_candidate']
    assert {person['name'] for person in first['participants']}=={'Alice','Bob'}
    assert all(person['role']=='co-mentioned' for person in first['participants'])
    assert service.query_timeline(filters={'expression_text':'Alice AND NOT Bob'})['items']==[]
    assert len(service.query_timeline(filters={'include_excluded':True})['items'])==3


def test_word_window_uses_verified_raw_and_sentence_coordinates_and_abstains_on_missing_maps(service):
    event(service)
    filters={'expression_text':'Alice AND NOT Bob','association':'word_window','window_words':0}
    page=service.query_timeline(filters=filters)
    assert [row['artifact_id'] for row in page['items']]==['date:a']
    assert page['items'][0]['participants'][0]['distance_words']==0
    service.db._conn.execute('UPDATE intelligence_artifacts SET locator_json=? WHERE artifact_id=?',
        (json.dumps({'char_start':999,'char_end':1002}),'mention:a:Bob'))
    assert not service.query_timeline(filters=filters)['items']
    service.db._conn.execute('UPDATE intelligence_artifacts SET parent_artifact_id=? WHERE artifact_id=?',('missing-block','sentence:a'))
    assert not service.query_timeline(filters={'expression_text':'NOT Bob','association':'word_window'})['items']
    assert service.query_timeline(filters={'expression_text':'Alice'})['items']


def test_calendar_ranges_overlap_imprecise_dates_and_handle_invalid_or_unresolved_dates(service):
    assert calendar_interval('2020-02')==('2020-02-01','2020-02-29')
    assert calendar_interval('2018')==('2018-01-01','2018-12-31')
    for invalid in ('0000','2020-02-30','2020-2','20','2020-01-01 extra'):
        with pytest.raises(ValueError): calendar_interval(invalid)
    event(service)
    event(service,'b','On 2019-02-20 Alice arrived.','2019-02-20',mention_names=('Alice',))
    event(service,'unknown','Previously Alice arrived.','',mention_names=('Alice',))
    assert len(service.query_timeline(filters={'date_from':'2018-06','date_to':'2018-06'})['items'])==1
    assert len(service.query_timeline(filters={'include_unresolved':True})['items'])==3
    assert len(service.query_timeline(filters={'date_from':'2019','include_unresolved':True})['items'])==1
    with pytest.raises(ValueError): service.query_timeline(filters={'date_from':'2021','date_to':'2018'})


def test_complete_paging_scope_hidden_events_and_query_bound_cursors(service):
    for index in range(35): event(service,f'{index:03}',source='s1' if index%2 else 's2')
    query=ArtifactQuery(source_scope=SourceScope(source_ids=['s1']),limit=3)
    filters={'expression_text':'Alice AND Bob','excluded_artifact_ids':['date:001']}
    rows=read_all(service,query,filters)
    assert len(rows)==16 and len({row['event_id'] for row in rows})==16
    first=service.query_timeline(query,filters)
    assert service.query_timeline(replace(query,cursor=first['next_cursor']),{**filters,'window_words':4})['invalidated']
    service.db.save_artifact_revision('date:003',metadata={'tags':['edited']})
    assert service.query_timeline(replace(query,cursor=first['next_cursor']),filters)['invalidated']
    assert not service.query_timeline(ArtifactQuery(source_scope=SourceScope(unresolved_refs=['missing'])))['items']


def test_ambiguous_entity_names_fail_closed_and_canonical_bindings_work(service):
    event(service)
    service.db.upsert_artifact(ArtifactRecord(artifact_id='org:Alice',artifact_type='entity',exact_text='Alice',metadata={'entity_type':'ORG'}))
    with pytest.raises(ValueError,match='names more than one entity'): service.query_timeline(filters={'expression_text':'Alice'})
    assert service.query_timeline(filters={'expression_text':'"Alice (person)"','entity_bindings':{'Alice (person)':'person:Alice'}})['items']
    service.db.save_artifact_revision('person:Alice',review_state='rejected')
    with pytest.raises(ValueError,match='no longer current'):
        service.query_timeline(filters={'expression':{'op':'entity','entity_id':'person:Alice'}})


def test_saved_personal_views_keep_exclusions_without_editing_extraction_and_guard_concurrent_writers(service):
    identity=event(service)
    before=service.db.get_artifact(identity)
    snapshot=service.get_projection_views()
    arguments={'name':'Alice history','filters':{'expression_text':'Alice','excluded_artifact_ids':[identity]},
               'expected_token':snapshot['token'],'expected_project':snapshot['project_identity']}
    saved=service.save_projection_view(**arguments)
    assert len(saved['views'])==1 and saved['views'][0]['filters']['expression']['entity_id']=='person:Alice'
    assert service.db.get_artifact(identity)==before
    with pytest.raises(ValueError,match='changed'): service.save_projection_view(**arguments)
    reopened=service.get_projection_views()
    assert not service.query_timeline(filters=reopened['views'][0]['filters'])['items']
    removed=service.save_projection_view(view_id=saved['view_id'],delete=True,expected_token=reopened['token'],expected_project=reopened['project_identity'])
    assert removed['views']==[]


def test_projection_does_not_mutate_artifacts_and_obeys_cancellation(service):
    event(service)
    before=list(service.db._conn.execute('SELECT artifact_id,payload_hash,revision FROM intelligence_artifacts ORDER BY artifact_id'))
    assert service.query_timeline(filters={'expression_text':'Alice'})['items']
    assert service.query_timeline(cancelled=lambda:True)['cancelled']
    assert list(service.db._conn.execute('SELECT artifact_id,payload_hash,revision FROM intelligence_artifacts ORDER BY artifact_id'))==before


def test_filtered_empty_scan_pages_still_reach_later_matches(service,monkeypatch):
    from core.services.intelligence import event_projection
    monkeypatch.setattr(event_projection,'MAX_SCAN_BATCHES',1)
    monkeypatch.setattr(event_projection,'SCAN_BATCH_SIZE',2)
    for index in range(7): event(service,str(index),eligible=index>=5)
    first=service.query_timeline(ArtifactQuery(limit=2))
    assert not first['items'] and first['next_cursor']
    assert {row['artifact_id'] for row in read_all(service,ArtifactQuery(limit=2))}=={'date:5','date:6'}


def test_ambiguous_sentence_windows_never_prove_negation(service):
    event(service)
    original=service.db.get_artifact('sentence:a')
    service.db.upsert_artifact(ArtifactRecord(artifact_id='overlapping-current-sentence',source_id='s1',
        artifact_type='sentence',exact_text=original['exact_text'],locator=original['locator']))
    page=service.query_timeline()
    assert page['items'][0]['context_artifact_id'] is None
    assert not page['items'][0]['association_complete']
    assert not service.query_timeline(filters={'expression_text':'NOT Bob'})['items']


def test_legacy_eligibility_requires_explicit_reprocessing_or_diagnostics(service):
    event(service)
    service.db._conn.execute("UPDATE intelligence_artifacts SET metadata_json=? WHERE artifact_id='date:a'",
        (json.dumps({'normalized_date':'2018','exact_text':'2018'}),))
    assert not service.query_timeline()['items']
    diagnostic=service.query_timeline(filters={'include_excluded':True})['items'][0]
    assert not diagnostic['event_candidate'] and 'eligibility not recorded' in diagnostic['exclusion_reason']


def test_normalized_sentence_offsets_handle_soft_hyphens_and_punctuation_windows(service):
    event(service,text='In 2018, Alice met Bob.')
    sentence=service.db.get_artifact('sentence:a')
    block=service.db.get_artifact('block:a')
    raw=block['exact_text'].replace('Alice','Al\u00ad\nice')
    locator={**sentence['locator'],'char_end':len(raw)}
    service.db._conn.execute('UPDATE intelligence_artifacts SET exact_text=? WHERE artifact_id=?',(raw,'block:a'))
    service.db._conn.execute('UPDATE intelligence_artifacts SET locator_json=? WHERE artifact_id=?',(json.dumps(locator),'sentence:a'))
    rows=service.query_timeline(filters={'expression_text':'Alice AND NOT Bob','association':'word_window','window_words':0})['items']
    assert len(rows)==1 and rows[0]['participants'][0]['distance_words']==0


def test_saved_identity_survives_canonical_rename_and_cross_project_saves_are_rejected(service):
    event(service)
    snapshot=service.get_projection_views()
    saved=service.save_projection_view(name='Alice filter',filters={'expression_text':'Alice'},
        expected_token=snapshot['token'],expected_project=snapshot['project_identity'])
    service.db._conn.execute("UPDATE intelligence_artifacts SET exact_text='Alicia' WHERE artifact_id='person:Alice'")
    assert service.query_timeline(filters=saved['views'][0]['filters'])['items']
    with pytest.raises(ValueError,match='changed'):
        service.save_projection_view(name='Wrong project',filters={},expected_token=saved['token'],expected_project=(1,2))
    assert len(service.get_projection_views()['views'])==1


def test_calendar_predicates_run_before_paging_and_respect_reviewed_dates(service,monkeypatch):
    from core.services.intelligence import event_projection
    monkeypatch.setattr(event_projection,'MAX_SCAN_BATCHES',1)
    monkeypatch.setattr(event_projection,'SCAN_BATCH_SIZE',2)
    for year in range(2010,2019):
        event(service,str(year),f'In {year} Alice arrived.',str(year),mention_names=('Alice',))
    page=service.query_timeline(ArtifactQuery(limit=2),{'date_from':'2018-06','date_to':'2018-06'})
    assert len(page['items'])==1 and page['items'][0]['date']=='2018' and not page['next_cursor']
    service.db.save_artifact_revision('date:2010',metadata={'normalized_date':'2018-06-20'})
    rows=read_all(service,ArtifactQuery(limit=2),{'date_from':'2018-06','date_to':'2018-06'})
    assert {row['artifact_id'] for row in rows}=={'date:2010','date:2018'}


def test_confirmed_entity_aliases_keep_saved_boolean_filters_current(service):
    event(service)
    expression={'op':'entity','entity_id':'person:Alice'}
    target=entity(service,'Alicia')
    service.db.save_artifact_revision('person:Alice',review_state='superseded')
    service.db.record_artifact_alias('person:Alice',target,'migrated','Explicit confirmed merge')
    service.db._conn.execute("UPDATE intelligence_artifacts SET parent_artifact_id=? WHERE artifact_id='mention:a:Alice'",(target,))
    page=service.query_timeline(filters={'expression':expression})
    assert page['items'] and page['filter_expression']['entity_id']==target


def test_large_event_page_respects_bulk_reader_limits_and_returns_every_match(service,monkeypatch):
    for index in range(140): event(service,f'{index:03}')
    sizes=[]
    original=service.db.get_artifacts_by_ids
    def bounded(identities):
        sizes.append(len(identities)); return original(identities)
    monkeypatch.setattr(service.db,'get_artifacts_by_ids',bounded)
    page=service.query_timeline(ArtifactQuery(limit=200),{'expression_text':'Alice AND Bob'})
    assert len(page['items'])==140 and not page['next_cursor']
    assert max(sizes)==128


def test_large_valid_identity_bindings_do_not_overflow_or_invalidate_cursors(service):
    for index in range(7): event(service,str(index))
    filters={'expression_text':'Alice','entity_bindings':{('Alias '+str(i)+'x'*490):'person:Alice' for i in range(64)}}
    page=service.query_timeline(ArtifactQuery(limit=2),filters)
    assert page['next_cursor'] and len(page['next_cursor'])<2048
    assert len(read_all(service,ArtifactQuery(limit=2),filters))==7


def test_named_entity_filter_reads_only_pages_near_its_mentions(service):
    from core.db.event_projection_queries import entity_page_filter
    from core.models.event_projection import coerce_filter
    event(service,'near','In 2018 Alice met Bob.','2018')
    event(service,'far','In 2019 Carol arrived.','2019',mention_names=('Carol',))
    service.db._conn.execute("UPDATE intelligence_artifacts SET locator_json=json_set(locator_json,'$.page',9) "
                             "WHERE artifact_id IN ('date:far','mention:far:Carol','sentence:far')")
    service.db._conn.execute("UPDATE intelligence_artifacts SET locator_json=json_set(locator_json,'$.page',0) "
                             "WHERE artifact_id LIKE 'mention:near:%'")   # a mention without a page rules nothing out
    filters=coerce_filter({'expression':{'op':'entity','entity_id':'person:Alice'}})
    page=service.db.query_event_dates(ArtifactQuery(artifact_types=['date_mention'],order_by='date'),filters)
    assert [row['artifact_id'] for row in page['items']]==['date:near']
    assert [row['event_id'] for row in read_all(service,filters={'expression_text':'Alice'})]==['event:date:near']
    assert entity_page_filter(coerce_filter({'association':'event','expression':{'op':'entity','entity_id':'x'}})) is None
    negated={'op':'not','children':[{'op':'entity','entity_id':'person:Alice'}]}
    assert entity_page_filter(coerce_filter({'expression':negated})) is None
