"""Atomic decisions, exact source preservation, stale/foreign guards and durable undo."""
import json
import sqlite3
from types import SimpleNamespace
import pytest
from core.db.intelligence_db import IntelligenceDB
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.artifact_service import ArtifactService


@pytest.fixture
def service():
    metadata = {}
    pm = SimpleNamespace(_conn=sqlite3.connect(':memory:', check_same_thread=False),
        get_metadata=lambda key,default=None:metadata.get(key,default),set_metadata=lambda key,value:metadata.__setitem__(key,value))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    yield ArtifactService(pm)
    pm._conn.close()


def publish(service, identity, kind='entity', source='s', **kwargs):
    defaults = {'exact_text':identity, 'metadata':{'entity_type':'PERSON'},'normalized_key':identity}
    defaults.update(kwargs)
    service.db.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id=source, artifact_type=kind, **defaults))


def decide(service, identity, command, payload=None):
    preview = service.prepare_review_decision(identity, command, payload)
    return service.execute_review_command(identity,command,payload=payload,expected_token=preview['token'],expected_project=preview['project_identity'])


def test_merge_moves_all_mentions_and_edges_with_history_and_reversible_rules(service):
    for identity in ('a','b'): publish(service,identity)
    for identity in ('m1','m2'):
        publish(service,identity,'entity_mention',parent_artifact_id='a')
        service.link_artifacts(identity,'a','mention_of',evidence_artifact_ids=[identity])
    signature = service.db.knowledge_signature()
    result = decide(service,'a','entity_merge',{'target_id':'b'})
    assert result['moved_mentions'] == 2
    assert service.db.resolve_entity_alias('PERSON','a') == 'b'
    assert service.db.resolve_entity_mention_parent('m1') == 'b'
    assert service.db.get_artifact('m1')['parent_artifact_id'] == 'b'
    assert service.db.knowledge_signature() != signature
    edges = service.db.list_edges('m1')
    assert any(edge['target_artifact_id']=='b' and any(item['review_state']=='verified' for item in edge['assertions']) for edge in edges)
    assert service.get_revisions('m1')
    service.execute_review_command('a','undo',receipt=json.loads(json.dumps(result['receipt'])))
    assert service.db.get_artifact('a')['review_state'] == 'unreviewed'
    assert service.db.get_artifact('m1')['parent_artifact_id'] == 'a'
    assert service.db.resolve_entity_alias('PERSON','a') is None
    assert service.db.resolve_entity_mention_parent('m1') is None
    with pytest.raises(ValueError,match='already been used'):
        service.execute_review_command('a','undo',receipt=result['receipt'])


def test_never_merge_is_enforced_and_undoable(service):
    for identity in ('a','b'): publish(service,identity)
    result = decide(service,'a','entity_never_merge',{'target_id':'b'})
    with pytest.raises(ValueError,match='Never merge'):
        decide(service,'b','entity_merge',{'target_id':'a'})
    service.execute_review_command('a','undo',receipt=result['receipt'])
    assert decide(service,'a','entity_merge',{'target_id':'b'})['ok']


def test_split_rejects_foreign_mentions_and_creates_distinct_same_name_entities(service):
    for identity in ('a','b'): publish(service,identity)
    publish(service,'m1','entity_mention',parent_artifact_id='a')
    publish(service,'m2','entity_mention',parent_artifact_id='b')
    with pytest.raises(ValueError,match='Every selected mention'):
        decide(service,'a','entity_split',{'mention_ids':['m1','m2'],'display_name':'New name'})
    assert service.db.get_artifact('m1')['parent_artifact_id'] == 'a'
    result = decide(service,'a','entity_split',{'mention_ids':['m1'],'display_name':'New name'})
    target = result['target_artifact_id']
    assert service.db.get_artifact('m1')['exact_text'] == 'm1'
    assert service.db.get_artifact('m1')['parent_artifact_id'] == target
    service.execute_review_command('a','undo',receipt=result['receipt'])
    assert service.db.get_artifact(target)['review_state'] == 'rejected'
    second = decide(service,'a','entity_split',{'mention_ids':['m1'],'display_name':'New name'})
    assert second['target_artifact_id'] != target


def test_tokens_and_journal_stop_stale_edits_cross_project_and_forged_undo(service):
    for identity in ('a','b'): publish(service,identity)
    preview = service.prepare_review_decision('a','entity_merge',{'target_id':'b'})
    publish(service,'m','entity_mention',parent_artifact_id='a')
    with pytest.raises(ValueError,match='changed'):
        service.execute_review_command('a','entity_merge',payload={'target_id':'b'},expected_token=preview['token'])
    with pytest.raises(ValueError,match='Project changed'):
        service.execute_review_command('a','entity_merge',payload={'target_id':'b'},expected_project=[0,0])
    result = decide(service,'a','entity_merge',{'target_id':'b'})
    publish(service,'later','entity_mention',parent_artifact_id='b')
    with pytest.raises(ValueError,match='Newer changes'):
        service.execute_review_command('a','undo',receipt=result['receipt'])
    publish(service,'text','sentence')
    saved = service.execute_review_command('text','verify')
    forged = {**saved['receipt'],'before':{'locator':{'page':999},'metadata':{}} ,'command':'repair'}
    service.execute_review_command('text','undo',receipt=forged)
    assert service.db.get_artifact('text')['locator'] == {}
    with pytest.raises(ValueError,match='unavailable'):
        service.execute_review_command('text','undo',receipt={'decision_id':'unknown'})


def test_atomic_rollback_includes_rules_revisions_and_edge_assertions(service,monkeypatch):
    for identity in ('a','b'): publish(service,identity)
    publish(service,'m','entity_mention',parent_artifact_id='a')
    original = service.link_artifacts
    def fail(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('Publication failed')
    monkeypatch.setattr(service,'link_artifacts',fail)
    with pytest.raises(RuntimeError,match='Publication failed'):
        decide(service,'a','entity_merge',{'target_id':'b'})
    assert service.db.get_artifact('a')['review_state'] == 'unreviewed'
    assert service.db.get_artifact('m')['parent_artifact_id'] == 'a'
    assert service.db.resolve_entity_alias('PERSON','a') is None
    assert service.db._conn.execute('SELECT COUNT(*) FROM intelligence_review_decisions').fetchone()[0] == 0
    assert not service.db.list_edges('m')


def relation(service):
    publish(service,'claim','sentence',metadata={})
    publish(service,'evidence','sentence',metadata={})
    edge = service.link_artifacts('evidence','claim','supports',confidence=.7,evidence_artifact_ids=['evidence'],created_by='model')
    return service.db.list_edge_assertions(edge)[0]['assertion_id']


def test_relation_queue_counts_individual_assertions_scopes_evidence_and_undo(service):
    identity = relation(service)
    queue = service.get_review_queue('relations','s')
    assert queue['remaining'] == 1 and queue['row']['assertion_id'] == identity
    assert service.get_review_queue('relations','other')['remaining'] == 0
    source_revision = service.db.get_artifact('evidence')['revision']
    saved = decide(service,identity,'relation_verify')
    assert service.get_review_queue('relations')['remaining'] == 0
    service.execute_review_command(identity,'undo',receipt=saved['receipt'])
    assert service.get_review_queue('relations')['remaining'] == 1
    assert service.db.get_artifact('evidence')['revision'] == source_revision
    service.execute_review_command('claim','reject')
    with pytest.raises(ValueError,match='eligible'):
        decide(service,identity,'relation_verify')
    assert decide(service,identity,'relation_reject')['ok']


def test_explicit_migration_preserves_new_quote_method_and_machine_metadata(service):
    publish(service,'old','sentence',exact_text='Old quote',metadata={'class_label':'claim','class_scores':{'claim':.9},'producer':{'producer_id':'old'},'migration_conflict':{'reason':'changed'}},review_state='corrected',status='stale')
    publish(service,'new','sentence',exact_text='New verbatim quote',metadata={'class_label':'unknown','class_scores':{'claim':.2},'producer':{'producer_id':'new'}},model_name='new-model')
    with pytest.raises(ValueError,match='Confirm'):
        decide(service,'old','migration_resolve',{'target_id':'new'})
    saved = decide(service,'old','migration_resolve',{'target_id':'new','correspondence_confirmed':True})
    row = service.db.get_artifact('new')
    assert row['exact_text'] == 'New verbatim quote' and row['model_name']=='new-model'
    assert row['metadata']['class_label'] == 'claim' and row['metadata']['producer']['producer_id'] == 'new'
    assert row['metadata']['class_scores'] == {'claim':.2}
    assert service.db.resolve_artifact_alias('old')['new_artifact_id'] == 'new'
    assert service.get_review_queue('migration')['remaining'] == 0
    service.execute_review_command('old','undo',receipt=saved['receipt'])
    assert service.db.get_artifact('old')['metadata']['migration_conflict']
    assert service.db.get_artifact('new')['metadata']['class_label'] == 'unknown'


def test_migration_refuses_other_sources_types_and_reviewed_replacements(service):
    publish(service,'old','sentence',metadata={'migration_conflict':{'reason':'changed'}},review_state='corrected')
    publish(service,'foreign','sentence',source='other')
    publish(service,'wrong','entity')
    publish(service,'reviewed','sentence',review_state='verified')
    for identity in ('foreign','wrong','reviewed'):
        with pytest.raises(ValueError):
            decide(service,'old','migration_resolve',{'target_id':identity,'correspondence_confirmed':True})


def test_relation_missing_endpoint_can_be_rejected_and_full_assertion_changes_block_undo(service):
    identity = relation(service)
    service.db._conn.execute("DELETE FROM intelligence_artifacts WHERE artifact_id='claim'")
    result = decide(service,identity,'relation_reject')
    assert result['ok']
    service.db._conn.execute('UPDATE intelligence_edge_assertions SET confidence=.1 WHERE assertion_id=?',(identity,))
    with pytest.raises(ValueError,match='Newer changes'):
        service.execute_review_command(identity,'undo',receipt=result['receipt'])


def test_real_entity_structural_vocabulary_moves_and_undoes_both_directions(service):
    for identity in ('a','b'): publish(service,identity)
    publish(service,'quote','sentence',metadata={})
    publish(service,'m','entity_mention',parent_artifact_id='a',metadata={'entity_type':'PERSON','evidence_artifact_id':'quote'})
    service.link_artifacts('m','a','mention_of',evidence_artifact_ids=['quote'])
    service.link_artifacts('a','quote','mentioned_in',evidence_artifact_ids=['quote'])
    saved = decide(service,'a','entity_merge',{'target_id':'b'})
    assert all(item['review_state']=='rejected' for edge in service.db.list_edges('a') for item in edge['assertions'])
    assert any(edge['edge_type']=='mentioned_in' and edge['target_artifact_id']=='quote' for edge in service.db.list_edges('b'))
    assert service.get_review_queue('relations')['remaining']==0  # structural edges are not semantic proposals
    service.execute_review_command('a','undo',receipt=saved['receipt'])
    assert any(item['review_state']=='unreviewed' for edge in service.db.list_edges('a') for item in edge['assertions'])


def test_citation_migration_keeps_unresolved_entry_conflict_and_reversible_assignment(service):
    from core.services.intelligence.review_migration import ReviewMigration, citation_key
    publish(service,'old','in_text_citation',metadata={'raw_text':'(Smith 1999)','assigned_bibliography_artifact_id':'absent'},review_state='corrected')
    publish(service,'new','in_text_citation',exact_text='old',metadata={'raw_text':'(Smith 1999)'})
    assert ReviewMigration(service).carry_forward({'old'},{'new'},citation_key)=={'old'}
    assert 'bibliography' in service.db.get_artifact('old')['metadata']['migration_conflict']['reason']
    publish(service,'absent','citation_entry',metadata={})
    result = decide(service,'old','migration_resolve',{'target_id':'new','correspondence_confirmed':True})
    assert service.db.citation_assignments(artifact_ids=['new'])['new']=='absent'
    service.execute_review_command('old','undo',receipt=result['receipt'])
    assert service.db.citation_assignments(artifact_ids=['new']).get('new') is None


def test_candidate_search_can_retain_selected_target_beyond_first_page(service):
    publish(service,'source')
    for index in range(81): publish(service,f'e{index:03}')
    page = service.query_decision_candidates('source','entity_merge',target_id='e000')
    assert page['next_cursor'] and any(row['artifact_id']=='e000' for row in page['items'])
    found = service.query_decision_candidates('source','entity_merge',text='e079')
    assert any(row['artifact_id']=='e079' for row in found['items'])
    assert len(page['items']) <= 51


def test_alias_chains_and_pinned_mentions_follow_later_merges(service):
    for identity in ('a','b','c'): publish(service,identity)
    publish(service,'m','entity_mention',parent_artifact_id='a')
    decide(service,'a','entity_merge',{'target_id':'b'})
    decide(service,'b','entity_merge',{'target_id':'c'})
    assert service.db.resolve_entity_alias('PERSON','a')=='c'
    assert service.db.resolve_entity_mention_parent('m')=='c'
    service.db.set_entity_rule('alias','PERSON','c',target_artifact_id='a')
    with pytest.raises(ValueError,match='cycle'):
        service.db.resolve_entity_alias('PERSON','a')


def test_rerun_relations_use_split_occurrence_identity_instead_of_group_default(service):
    from core.services.intelligence.entity_extraction_pipeline import EntityExtractionPipeline
    from core.models.intelligence_models import EntityMention
    for identity in ('old','split','other'): publish(service,identity)
    publish(service,'quote','sentence',exact_text='A met B.',metadata={})
    mentions = [EntityMention('A','PERSON',sentence_id='quote',normalized_key='a',metadata={'canonical_artifact_id':'split'}),
                EntityMention('B','PERSON',sentence_id='quote',normalized_key='b',metadata={'canonical_artifact_id':'other'})]
    pipeline = EntityExtractionPipeline(service.project_manager,service)
    pipeline._write_relations(service.db,mentions,{('PERSON','a'):'old',('PERSON','b'):'other'},[{'artifact_id':'quote','exact_text':'A met B.'}])
    assert any(edge['edge_type']=='co_occurs_with' for edge in service.db.list_edges('split'))
    assert not service.db.list_edges('old')


def test_grouping_retires_unreviewed_derived_relations_and_marks_regeneration(service):
    for identity in ('a','b','other'): publish(service,identity)
    publish(service,'m','entity_mention',parent_artifact_id='a')
    edge = service.link_artifacts('a','other','co_occurs_with',created_by='entity_pipeline')
    saved = decide(service,'a','entity_split',{'mention_ids':['m'],'display_name':'Specific person'})
    assert service.db.list_edge_assertions(edge)[0]['review_state']=='superseded'
    assert service.db.get_stage_statuses('s')['entities']['status']=='stale'
    service.execute_review_command('a','undo',receipt=saved['receipt'])
    assert service.db.list_edge_assertions(edge)[0]['review_state']=='unreviewed'


def test_opaque_receipt_survives_database_reopen_but_not_a_foreign_project(service,tmp_path):
    for identity in ('a','b'): publish(service,identity)
    saved = decide(service,'a','entity_never_merge',{'target_id':'b'})
    service.db._conn.commit()
    path = tmp_path/'project.sqlite'
    copy = sqlite3.connect(str(path))
    service.db._conn.backup(copy)
    copy.close()
    reopened = sqlite3.connect(str(path))
    pm = SimpleNamespace(_conn=reopened)
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    other = ArtifactService(pm)
    try:
        other.execute_review_command('a','undo',receipt=json.loads(json.dumps(saved['receipt'])))
        assert other.db._conn.execute("SELECT COUNT(*) FROM intelligence_entity_rules WHERE rule_type='never_merge'").fetchone()[0]==0
        service.db._conn.execute('DELETE FROM intelligence_review_decisions')
        with pytest.raises(ValueError,match='unavailable'):
            service.execute_review_command('a','undo',receipt=saved['receipt'])
    finally:
        reopened.close()


def test_keep_separate_constraint_survives_merging_one_side_into_another_group(service):
    for identity in ('a','b','c'): publish(service,identity)
    decide(service,'a','entity_never_merge',{'target_id':'c'})
    decide(service,'a','entity_merge',{'target_id':'b'})
    with pytest.raises(ValueError,match='Never merge'):
        decide(service,'b','entity_merge',{'target_id':'c'})
