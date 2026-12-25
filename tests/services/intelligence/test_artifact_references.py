"""Saved reference snapshots, canonical state and owned field-help registration."""
import sqlite3
from types import SimpleNamespace
import pytest
from core.db.intelligence_db import IntelligenceDB
from core.models.artifact_reference import ArtifactRef
from core.models.intelligence_models import ArtifactRecord
from core.models.producer_models import deterministic
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.artifact_references import highlight_reference
from core.help.help_registry import HelpRegistry
from core.plugins.papyrus_api import _PluginIntelligenceNamespace
from core.plugins.artifact_type_registration import cleanup


@pytest.fixture
def service():
    sources = [{'id': 's', 'title': 'paper.pdf', 'path': '/a/paper.pdf', 'state': {}},
               {'id': 'other', 'title': 'paper.pdf', 'path': '/b/paper.pdf', 'state': {}}]
    pm = SimpleNamespace(_conn=sqlite3.connect(':memory:', check_same_thread=False),
        list_sources=lambda **_: sources,
        get_source_record_by_path=lambda path: next((s for s in sources if s['path'] == path), None))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    yield ArtifactService(pm)
    pm._conn.close()


def publish(service, identity='a', **kwargs):
    data = dict(source_id='s', artifact_type='sentence', exact_text='A literal <tag> quote.', revision=1)
    data.update(kwargs)
    service.db.upsert_artifact(deterministic('sentence_segmentation', '3.1').stamp(
        ArtifactRecord(artifact_id=identity, **data)))


def test_reference_roundtrip_preserves_snapshot_revision_and_scope():
    ref = ArtifactRef.from_value({'artifact_id': 'a', 'quote': '<b>literal</b>',
        'metadata': {'revision': 4}, 'source_id': 's', 'source_locator': {'page': 9}})
    assert ArtifactRef.from_value({'artifact_ref': ref.to_dict()}) == ref
    assert ref.revision == 4 and ref.quote == '<b>literal</b>'


def test_current_reference_is_not_resolved_by_duplicate_filename(service):
    publish(service)
    result = service.resolve_reference({'artifact_id': 'a', 'quote': '<tag>', 'source_id': 's'})
    assert result['source_path'] == '/a/paper.pdf'
    assert result['row']['exact_text'] == 'A literal <tag> quote.'
    assert result['can_jump'] and result['state'] == 'unreviewed'
    assert 'differs' not in result['summary']
    assert 'sentence_segmentation v3.1' in result['method'] and 'no model used' in result['method']
    assert service.resolve_reference({'artifact_id': 'a', 'source_id': 'other'})['state'] == 'unresolved'


def test_migration_keeps_old_quote_and_uses_confirmed_current_row(service):
    publish(service, 'old', status='superseded')
    publish(service, 'new', exact_text='A revised passage.', review_state='corrected')
    service.db.record_artifact_alias('old', 'new', 'migrated')
    result = service.resolve_reference({'artifact_id': 'old', 'quote': 'A literal <tag> quote.'})
    assert result['reference']['artifact_id'] == 'old'
    assert result['reference']['quote'] == 'A literal <tag> quote.'
    assert result['row']['artifact_id'] == 'new'
    assert result['state'] == 'migrated' and result['can_jump']
    assert 'Current text differs' in result['summary'] and 'Corrected' in result['summary']
    service.db.record_artifact_alias('new', 'old', 'migrated')
    assert service.resolve_reference({'artifact_id': 'old'})['state'] == 'unresolved'


@pytest.mark.parametrize('target,kind,source', [('missing','sentence','s'), ('foreign','sentence','other'), ('entity','entity','s')])
def test_bad_alias_destinations_do_not_fall_back_to_text(service,target,kind,source):
    publish(service)
    if target != 'missing': publish(service,target,artifact_type=kind,source_id=source)
    service.db.record_artifact_alias('a',target,'migrated')
    result = service.resolve_reference({'artifact_id':'a','quote':'A literal <tag> quote.'})
    assert result['state']=='unresolved' and not result['can_jump']


def test_conflict_missing_legacy_changed_rejected_stale_and_removed_are_honest(service):
    assert service.resolve_reference({'quote': 'no id'})['state'] == 'legacy'
    assert service.resolve_reference({'artifact_id': 'missing'})['state'] == 'missing'
    publish(service, revision=3, status='stale', review_state='rejected')
    result = service.resolve_reference({'artifact_id': 'a', 'revision': 1})
    assert all(text in result['summary'] for text in ['Rejected', 'Changed since', 'Stale'])
    assert result['can_jump']  # Historical evidence remains inspectable, not endorsed.
    service.db.record_artifact_alias('a',None,'needs_review')
    assert not service.resolve_reference({'artifact_id':'a'})['can_jump']
    service.db._conn.execute('DELETE FROM intelligence_artifact_aliases')
    service.project_manager.list_sources()[0]['state']['is_removed'] = True
    assert not service.resolve_reference({'artifact_id':'a'})['can_jump']
    assert 'Source removed' in service.resolve_reference({'artifact_id':'a'})['summary']


def test_highlight_adapter_never_invents_artifact_identity(service):
    pm = service.project_manager
    assert highlight_reference(pm,'/a/paper.pdf','UserNote1','quote') == {}
    identity = ArtifactRecord.stable_id('s','annotation','highlights','UserNote1')
    publish(service,identity,artifact_type='annotation')
    assert highlight_reference(pm,'/a/paper.pdf','UserNote1','original')['artifact_id'] == identity
    assert highlight_reference(pm,'/b/paper.pdf','UserNote1','original') == {}


def test_plugin_field_help_is_typed_searchable_owned_and_removed(service):
    registry = HelpRegistry()
    core = SimpleNamespace(artifact_service=service,help_service=SimpleNamespace(help_registry=registry))
    plugin = _PluginIntelligenceNamespace(core,'example',[],[])
    field = {'path':'metadata.stance','label':'Stance','kind':'choice','choices':('for','against'),
             'description':'How this passage positions the proposal.\nChoose for or against.'}
    identity = plugin.register_artifact_type('opinion',{'review_fields':[field]})
    spec = service.get_review_fields({'artifact_type':identity})[-1]
    assert spec.description.startswith('How this passage')
    assert registry.get(spec.help_topic).plugin_id == 'example'
    assert registry.search('positions')[0].id == spec.help_topic
    assert 'help_topic' not in field  # Registration must not mutate plugin input.
    with pytest.raises(ValueError,match='namespace'):
        plugin.register_artifact_type('another.opinion',{})
    with pytest.raises(ValueError,match='editable metadata'):
        plugin.register_artifact_type('invalid',{'review_fields':[{'path':'model_name','label':'Model'}]})
    cleanup(plugin)
    assert registry.get(spec.help_topic) is None
    assert identity not in service.list_registered_extensions()['artifact_types']


def test_citation_search_reuses_scoped_eligibility_and_returns_refs(service):
    from core.services.intelligence.hybrid_retrieval_service import HybridRetrievalService
    from core.api.search_api import SearchAPI
    for identity,source,review in [('current','s','verified'),('rejected','s','rejected'),('foreign','other','verified')]:
        publish(service,identity,source_id=source,artifact_type='block',review_state=review,
                exact_text='Election reform improves participation (Smith 2018).',metadata={'has_citation':True})
    retrieval=HybridRetrievalService(service.project_manager,None,service)
    matches=retrieval.search_citations('Election reform', ['/a/paper.pdf'])
    assert [item['artifact_id'] for item in matches]==['current']
    assert matches[0]['metadata']['revision']==1
    assert retrieval.search_citations('Election reform', ['unresolved.pdf'])==[]
    compatibility=SearchAPI.extract_mathematical_citations('Election reform',['/a/paper.pdf'],service.project_manager,None)
    assert compatibility[0]['artifact_id']=='current' and compatibility[0]['text']==matches[0]['exact_text']
