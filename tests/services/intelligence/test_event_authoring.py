"""Guarded event authoring against a real PDF and canonical candidate decisions."""
import uuid
import pytest
from core.services.intelligence.event_authoring import validate
from .test_reference_notes import service
from .test_event_projection import event


def values(**changes):
    return {'summary':'The city adopted voting reform.', 'date':'2018','date_end':'2020',
            'certainty':'likely','decision':'accepted','roles':{},**changes}


def create(service, **changes):
    preview=service.prepare(service.reference)
    return service.save_event(service.reference,values(**changes),expected_token=preview['token'],
        expected_project=preview['project_identity'],request_id=str(uuid.uuid4()))


def test_manual_event_preserves_pdf_quote_geometry_and_calendar_interval(service):
    result=create(service)
    row=result['row']
    assert row['exact_text']==service.reference['quote']
    assert row['metadata']['producer']['method_kind']=='human' and row['model_name']=='none'
    target=service.anchors.resolve(row['artifact_id'])
    assert target.navigable and target.spans[0].rects
    page=service.artifacts.query_timeline(filters={'date_from':'2019','date_to':'2019'})
    item=page['items'][0]
    assert item['text']=='The city adopted voting reform.' and item['quote']==row['exact_text']
    assert item['authored'] and item['date_end']=='2020-12-31' and item['context_artifact_id']=='passage'
    assert not service.artifacts.query_timeline(filters={'date_from':'2021'})['items']
    assert service.db.get_artifact('passage')['exact_text']==row['exact_text']


def test_manual_event_request_is_idempotent_and_project_and_source_guarded(service):
    preview=service.prepare(service.reference)
    guard=dict(expected_token=preview['token'],expected_project=preview['project_identity'],request_id=str(uuid.uuid4()))
    first=service.save_event(service.reference,values(),**guard)
    assert service.save_event(service.reference,values(),**guard)['reused']
    with pytest.raises(ValueError,match='already used'):
        service.save_event(service.reference,values(summary='Different'),**guard)
    with pytest.raises(ValueError,match='Project changed'):
        service.save_event(service.reference,values(),**{**guard,'expected_project':[0,0]})
    service.db.save_artifact_revision('passage',field_changes={'confidence':.7})
    with pytest.raises(ValueError,match='source changed'):
        service.save_event(service.reference,values(),**{**guard,'request_id':str(uuid.uuid4())})
    assert service.db.get_artifact(first['row']['artifact_id'])['exact_text']==service.reference['quote']


def test_candidate_roles_decisions_are_guarded_and_reversible(service):
    identity=event(service.artifacts,source='s')
    snapshot=service.event_snapshot(identity)
    assert {p['name'] for p in snapshot['participants']}=={'Alice','Bob'}
    guard={'expected_project':snapshot['project_identity'],'expected_revision':snapshot['row']['revision']}
    saved=service.update_event(identity,values(roles={'person:Alice':'organizer'},decision='dismissed'),**guard)
    assert not service.artifacts.query_timeline()['items']
    assert service.artifacts.query_timeline(filters={'include_excluded':True})['items'][0]['exclusion_reason']=='Dismissed event candidate'
    with pytest.raises(ValueError,match='changed'):
        service.update_event(identity,values(),**guard)
    service.artifacts.execute_review_command(identity,'undo',receipt=saved['receipt'],
        expected_revision=saved['row']['revision'],expected_project=service.project_identity)
    assert service.artifacts.query_timeline()['items']
    fresh=service.event_snapshot(identity)
    accepted=service.update_event(identity,values(roles={'person:Alice':'organizer'}),
        expected_revision=fresh['row']['revision'],expected_project=service.project_identity)
    matched=service.artifacts.query_timeline(filters={'association':'event','expression_text':'Alice AND NOT Bob'})
    assert matched['items'][0]['participants'][0]['role']=='organizer'
    fresh=service.event_snapshot(identity)
    with pytest.raises(ValueError,match='co-mentions'):
        service.update_event(identity,values(roles={'unrecorded':'participant'}),
            expected_revision=fresh['row']['revision'],expected_project=service.project_identity)


@pytest.mark.parametrize('changes',[{'date':'2018-02-30'},{'date_end':'2017'}, {'summary':''},
    {'certainty':'certain'},{'decision':'real fact'},{'roles':{'Alice':'secret role'}}])
def test_invalid_event_fields_are_rejected(changes):
    with pytest.raises(ValueError): validate(values(**changes))


def test_manual_event_transaction_rolls_back(service,monkeypatch):
    original=service.db.upsert_artifact
    def broken(row):
        original(row)
        raise RuntimeError('interrupted')
    monkeypatch.setattr(service.db,'upsert_artifact',broken)
    with pytest.raises(RuntimeError,match='interrupted'): create(service)
    assert not service.db.list_artifacts(artifact_type='date_mention')
