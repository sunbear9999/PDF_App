"""Independent network assertion truth, evidence scope and complete paging."""
from dataclasses import replace
import pytest
from core.models.intelligence_models import ArtifactQuery, SourceScope
from .test_artifact_browsing import service
from .test_event_projection import event


def link(service,kind='co_occurs_with',context='a',accepted=False):
    event(service,context,source='s1' if context=='a' else 's2')
    edge=service.link_artifacts('person:Alice','person:Bob',kind,created_by='test',
        evidence_artifact_ids=['sentence:'+context],metadata={'reason':'Both are named in this recorded sentence.'})
    assertion=service.db.list_edge_assertions(edge)[0]['assertion_id']
    if accepted: service.db.set_edge_assertion_review_state(assertion,'verified')
    return assertion


def test_network_distinguishes_cooccurrence_candidates_and_accepted_semantics(service):
    link(service,accepted=True)
    link(service,'affiliation_candidate',accepted=True)
    link(service,'affiliated_with',accepted=True)
    page=service.query_entity_network()
    assert {row['relation_state'] for row in page['items']}=={'Co-occurrence observation','Candidate relationship','Accepted relationship'}
    assert all(row['exact_text']=='In 2018 Alice met Bob.' and row['artifact_id']=='sentence:a' for row in page['items'])
    accepted=service.query_entity_network(filters={'include_candidates':False})
    assert [row['relation_type'] for row in accepted['items']]==['affiliated_with']


def test_network_scope_evidence_and_review_changes_invalidate_pages(service):
    identity=link(service,'affiliated_with',accepted=True)
    other=link(service,'related_to',context='b')
    query=ArtifactQuery(source_scope=SourceScope(source_ids=['s1']),limit=1)
    assert len(service.query_entity_network(query)['items'])==1
    query=replace(query,source_scope=SourceScope())
    first=service.query_entity_network(query)
    assert first['next_cursor']
    second=service.query_entity_network(replace(query,cursor=first['next_cursor']))
    assert len(second['items'])==1 and not second['next_cursor']
    assert first['items'][0]['assertion_id']!=second['items'][0]['assertion_id']
    service.db.set_edge_assertion_review_state(other,'rejected')
    assert service.query_entity_network(replace(query,cursor=first['next_cursor']))['invalidated']
    assert len(service.query_entity_network()['items'])==1
    service.db.save_artifact_revision('sentence:a',field_changes={'status':'stale'})
    assert not service.query_entity_network()['items']


def test_network_focus_exclusions_missing_evidence_and_saved_perspectives(service):
    identity=link(service)
    assert service.query_entity_network(filters={'focus_entity_id':'person:Alice'})['items']
    assert not service.query_entity_network(filters={'excluded_assertion_ids':[identity]})['items']
    with pytest.raises(ValueError): service.query_entity_network(filters={'focus_entity_id':'missing'})
    state=service.get_projection_views()
    saved=service.save_projection_view(name='Alice connections',kind='network',filters={'focus_entity_id':'person:Alice'},
        scope={'source_ids':['s1'],'text':''},expected_token=state['token'],expected_project=state['project_identity'])
    view=saved['views'][0]
    assert view['kind']=='network' and view['scope']['source_ids']==['s1']
    service.db._conn.execute('DELETE FROM intelligence_artifacts WHERE artifact_id=?',('sentence:a',))
    assert not service.query_entity_network()['items']


def test_network_does_not_publish_artifacts_and_cancels(service):
    link(service)
    before=service.db.list_artifacts()
    assert service.query_entity_network()['items']
    assert service.db.list_artifacts()==before
    assert service.query_entity_network(cancelled=lambda:True)['cancelled']
