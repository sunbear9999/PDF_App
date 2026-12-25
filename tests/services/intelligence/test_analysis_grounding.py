"""Grounded analysis must remain scoped, honest, revision-aware and directional."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from core.models.analysis_focus import AnalysisFocus, focus_rows
from core.models.analysis_relations import directed_relation, normalize_analysis_relation
from core.models.intelligence_models import ArtifactRecord, GraphQualityContract
from core.engine.steps.intelligence_steps import GraphEnrichmentValidateStep
from core.plugins.plugin_step_protocol import StepContext
from core.services.intelligence.analysis_baseline_patch_service import AnalysisBaselinePatchService
from core.services.intelligence.analysis_evidence_preparation_service import AnalysisEvidencePreparationService
from core.services.intelligence.analysis_grounding import AnalysisEvidenceScope, artifact_snapshot
from core.services.intelligence.artifact_service import ArtifactService
from core.services.intelligence.deterministic_graph_analysis_service import DeterministicGraphAnalysisService
from core.services.intelligence.grounded_argument_graph_service import GroundedArgumentGraphService
from tests.test_universal_intelligence_system import PM


@pytest.fixture
def corpus():
    pm = PM()
    records = [
        ('a', 'claim', 'Solar subsidies increase adoption by reducing the initial installation cost.'),
        ('b', 'reasoning', 'Solar subsidies reduce the financing barriers faced by low income households.'),
        ('c', 'evidence', 'Solar subsidies increased installation rates by twenty percent in this trial.'),
        ('d', 'counterclaim', 'Wind energy remains costly when transmission connections require substantial upgrades.'),
    ]
    for identity, role, text in records:
        pm.db_intelligence.upsert_artifacts([
            ArtifactRecord(artifact_id=f'sentence:{identity}', source_id='s1', artifact_type='sentence',
                           exact_text=text, section_path=['Solar subsidies'],
                           metadata={'class_label': role}, locator={'page': 0}),
            ArtifactRecord(artifact_id=f'unit:{identity}', source_id='s1', artifact_type='argument_unit',
                           parent_artifact_id=f'sentence:{identity}', exact_text=text,
                           section_path=['Solar subsidies'], locator={'page': 0}, confidence=.99,
                           metadata={'argument_role': role, 'canonical_source_artifact_id': f'sentence:{identity}'}),
        ])
    return pm, ArtifactService(project_manager=pm)


def baseline(pm, focus=''):
    return GroundedArgumentGraphService().build(
        pm.db_intelligence.list_artifacts(limit=100), [], mode_id='argument_map',
        focus=focus, contract={})


def patch_node(graph, identity='unit:a'):
    return next(node for node in graph['entities'] if node['argument_unit_id'] == identity)


@pytest.mark.parametrize('inverse,canonical', [
    ('supported_by', 'supports'), ('reasoned_by', 'reasons'),
    ('attacked_by', 'refutes'), ('qualified_by', 'critiques'), ('limited_by', 'critiques'),
])
def test_inverse_spelling_swaps_endpoints_including_namespaced_legacy_edges(inverse, canonical):
    for value in (inverse, f'relation.{inverse}'):
        assert directed_relation('a', 'b', value) == ('b', 'a', canonical)
        edge = normalize_analysis_relation({'source': 'a', 'target': 'b', 'type': value, 'label': inverse})
        assert (edge['source'], edge['target'], edge['type']) == ('b', 'a', f'relation.{canonical}')
        assert edge['label'] == canonical


def test_no_semantic_links_are_inferred_from_roles_confidence_or_same_section(corpus):
    graph = baseline(corpus[0])
    assert len(graph['entities']) == 4
    assert graph['relations'] == []
    assert graph['quality']['limited_coverage']
    assert graph['quality']['semantic_relation_count'] == 0
    assert patch_node(graph, 'unit:d')['analysis_role'] == 'counterclaim'


def test_focus_is_an_eligibility_gate_not_a_rank_or_section_hint(corpus):
    graph = baseline(corpus[0], 'solar subsidies')
    assert {node['argument_unit_id'] for node in graph['entities']} == {'unit:a', 'unit:b', 'unit:c'}
    assert graph['quality']['focus_eligibility']['excluded_count'] == 1
    assert AnalysisFocus('RCV').matches({'exact_text': 'RCV improved participation.'})
    assert not AnalysisFocus('RCV').matches({'exact_text': 'Wind energy improved participation.'})


def test_reviewed_counterevidence_expands_only_one_hop_and_requires_scoped_proof():
    rows = [{'artifact_id': key, 'exact_text': text} for key, text in (
        ('a', 'Solar subsidies are effective.'), ('b', 'However this result failed replication.'),
        ('c', 'Further unrelated context remains excluded.'))]
    edge = {'source': 'b', 'target': 'a', 'type': 'refutes', 'verified': True, 'evidence_ids': ['b']}
    hop = {**edge, 'source': 'c', 'target': 'b', 'evidence_ids': ['c']}
    selected, metrics = focus_rows(rows, 'solar subsidies', [edge, hop])
    assert {row['artifact_id'] for row in selected} == {'a', 'b'}
    assert metrics['reviewed_context_count'] == 1
    for invalid in ({**edge, 'verified': False}, {**edge, 'type': 'co_occurs'},
                    {**edge, 'evidence_ids': ['foreign']}):
        assert [row['artifact_id'] for row in focus_rows(rows, 'solar subsidies', [invalid])[0]] == ['a']


def test_shared_parent_alias_does_not_attach_ambiguous_units():
    rows = [{'artifact_id': 'a', 'exact_text': 'Solar subsidies work.'},
            {'artifact_id': 'b', 'parent_artifact_id': 'shared', 'exact_text': 'Unrelated.'},
            {'artifact_id': 'c', 'parent_artifact_id': 'shared', 'exact_text': 'Also unrelated.'}]
    edge = {'source': 'shared', 'target': 'a', 'type': 'supports', 'verified': True, 'evidence_ids': ['a']}
    assert [row['artifact_id'] for row in focus_rows(rows, 'solar subsidies', [edge])[0]] == ['a']


def test_packets_do_not_fill_topic_gaps_or_accept_leaked_retrieval_sources(corpus):
    pm, artifacts = corpus
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id='foreign', source_id='s2', artifact_type='sentence',
        exact_text='Solar subsidies received a strong rating in an unrelated project source.'))
    retrieval = SimpleNamespace(build_plan=lambda *args, **kwargs: None,
                                retrieve=lambda plan: [SimpleNamespace(artifact_id='foreign', score=100)])
    service = AnalysisEvidencePreparationService(pm, artifacts, retrieval)
    packet = service.prepare(mode_id='argument_map', focus='solar subsidies', source_ids=['s1'])
    assert {item['artifact_id'] for item in packet['selected']} == {'sentence:a', 'sentence:b', 'sentence:c'}
    assert packet['focus_eligibility']['excluded_count'] == 1
    assert set(packet['artifact_snapshots']) == set(packet['alias_to_artifact_id'].values())
    empty = service.prepare(mode_id='argument_map', focus='quantum gravity', source_ids=['s1'])
    assert empty['selected_count'] == 0
    assert empty['focus_eligibility']['excluded_count'] == 4


def test_evidence_scope_rejects_unsupplied_ids_wrong_source_stale_or_changed_revision(corpus):
    pm, _ = corpus
    row = pm.db_intelligence.get_artifact('sentence:a')
    scope = AnalysisEvidenceScope(pm.db_intelligence, ['sentence:a'], source_ids=['s1'],
                                  snapshots={'sentence:a': artifact_snapshot(row)})
    assert scope.resolve('sentence:a')
    assert scope.resolve('sentence:b') is None
    assert AnalysisEvidenceScope(pm.db_intelligence, ['sentence:a'], source_ids=['s2']).resolve('sentence:a') is None
    changed = {'sentence:a': {'revision': row['revision'] + 1}}
    assert AnalysisEvidenceScope(pm.db_intelligence, ['sentence:a'], snapshots=changed).resolve('sentence:a') is None
    pm.db_intelligence.mark_artifact_ids_status(['sentence:a'], 'superseded')
    assert AnalysisEvidenceScope(pm.db_intelligence, ['sentence:a']).resolve('sentence:a') is None


def test_text_patch_preserves_baseline_identity_grounding_and_honest_partial_status(corpus):
    pm, _ = corpus
    graph = baseline(pm)
    original = deepcopy(graph)
    node = patch_node(graph)
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(graph,
        {'updates': [{'id': node['id'], 'label': 'Cost of solar adoption'}]},
        mode_id='argument_map', focus='', contract={})
    assert graph == original
    assert {item['id'] for item in result['entities']} == {item['id'] for item in graph['entities']}
    patched = next(item for item in result['entities'] if item['id'] == node['id'])
    assert patched['evidence_ids'] == node['evidence_ids']
    assert patched['analysis_role'] == node['analysis_role']
    assert patched['baseline_title'] == node['title']
    assert result['quality']['origin'] == 'enhanced'
    assert result['quality']['limited_coverage']
    assert result['relations'] == []
    assert pm.db_intelligence.get_artifact('unit:a')['exact_text'] == node['text']


@pytest.mark.parametrize('change', ['reviewed', 'evidence', 'role'])
def test_patch_cannot_overwrite_reviewed_values_quotes_or_reclassify_without_validation(corpus, change):
    pm, _ = corpus
    graph = baseline(pm)
    node = patch_node(graph, 'unit:c' if change == 'evidence' else 'unit:a')
    patch = {'id': node['id'], 'label': 'An unauthorized title'}
    if change == 'reviewed':
        node['review_state'] = 'verified'
    elif change == 'role':
        patch['role'] = 'counterclaim'
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(
        graph, {'updates': [patch]}, mode_id='argument_map', focus='', contract={})
    assert not result['diagnostics']['accepted_patch_ids']
    assert result['rejected_proposals']


def test_source_becoming_stale_during_generation_is_removed_even_from_fallback(corpus):
    pm, _ = corpus
    graph = baseline(pm)
    node = patch_node(graph)
    pm.db_intelligence.mark_artifact_ids_status(['sentence:a'], 'superseded')
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(
        graph, {'updates': [{'id': node['id'], 'label': 'A stale correction'}]},
        mode_id='argument_map', focus='', contract={}, attempt='repair')
    assert node['id'] not in {item['id'] for item in result['entities']}
    assert node['id'] in result['diagnostics']['stale_baseline_node_ids']
    assert not result['diagnostics']['needs_repair']


def test_relation_patch_is_directional_typed_and_a_suggestion_not_accepted_truth(corpus):
    pm, _ = corpus
    graph = baseline(pm)
    claim, evidence = patch_node(graph), patch_node(graph, 'unit:c')
    context = StepContext(project_manager=pm, state={
        'analysis_mode_id': 'argument_map', 'analysis_graph_contract': {},
        'analysis_evidence_aliases': {'q1': 'sentence:c'}, 'allowed_source_ids': ['s1']})
    raw = {'t': 'Solar subsidies', 'u': [], 'x': [{
        'a': claim['id'], 'b': evidence['id'], 'r': 'supported_by', 'q': ['q1'],
        'why': 'The reported installation increase supports the claim about adoption.'}]}
    output = json.loads(GraphEnrichmentValidateStep().execute(context, {
        'source_id': 's1', 'graph': {'argument_baseline': graph}, 'enrichment': raw}).raw_value)
    assert len(output['relations']) == 1
    edge = output['relations'][0]
    assert (edge['source'], edge['target']) == (evidence['id'], claim['id'])
    assert edge['type'] == 'relation.supports'
    assert edge['suggested'] and not edge['verified']
    assert edge['grounding'] == 'model_proposal'
    assert pm.db_intelligence.list_edges('sentence:c') == []
    assert output['quality']['limited_coverage']


@pytest.mark.parametrize('error', ['foreign_alias', 'wrong_ontology', 'unknown_node', 'missing_explanation'])
def test_invalid_relation_patch_never_changes_topology(corpus, error):
    pm, _ = corpus
    graph = baseline(pm)
    claim, evidence = patch_node(graph), patch_node(graph, 'unit:c')
    edge = {'a': evidence['id'], 'b': claim['id'], 'r': 'supports', 'q': ['q1'],
            'why': 'Measured installation increases substantiate the stated adoption claim.'}
    if error == 'foreign_alias':
        edge['q'] = ['sentence:c']
    elif error == 'wrong_ontology':
        edge['a'], edge['b'] = claim['id'], evidence['id']
    elif error == 'unknown_node':
        edge['b'] = 'fabricated'
    else:
        edge['why'] = ''
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(
        graph, {'updates': [], 'x': [edge]}, mode_id='argument_map', focus='', contract={},
        aliases={'q1': 'sentence:c'}, source_ids=['s1'])
    assert result['relations'] == []
    assert result['rejected_proposals']


def test_reviewed_relations_are_available_in_fast_baseline_and_revocation_invalidates_them(corpus):
    pm, artifacts = corpus
    edge_id = artifacts.link_artifacts('unit:b', 'unit:a', 'supports', evidence_artifact_ids=['sentence:b'])
    assertion = pm.db_intelligence.list_edge_assertions(edge_id)[0]
    artifacts.set_edge_assertion_review_state(assertion['assertion_id'], 'verified')
    envelope = DeterministicGraphAnalysisService(pm, artifacts).run(
        source_ids=['s1'], mode_id='argument_map', params={'baseline_only': True}, persist=False)
    graph = envelope.output['argument_baseline']
    assert len(graph['relations']) == 1
    assert graph['relations'][0]['grounding'] == 'reviewed_assertion'
    artifacts.set_edge_assertion_review_state(assertion['assertion_id'], 'rejected')
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(
        graph, {'updates': []}, mode_id='argument_map', focus='', contract={})
    assert result['relations'] == []


def test_structural_containment_is_not_an_argument_branch_or_semantic_link():
    nodes = [{'id': 'a', 'analysis_role': 'claim'}, {'id': 'b', 'analysis_role': 'reasoning'}]
    graph = GroundedArgumentGraphService.measure(nodes, [{'source': 'b', 'target': 'a',
                'type': 'relation.part_of', 'semantic': False}], GraphQualityContract())
    assert graph['connected']
    assert graph['branch_count'] == graph['analytical_relation_count'] == graph['semantic_relation_count'] == 0
    assert graph['structural_relation_count'] == 1
    assert not graph['meets_requested_contract']


def test_specialized_template_cannot_invent_polarity_or_reuse_source_identity_for_user_focus(corpus):
    graph = GroundedArgumentGraphService().build(
        corpus[0].db_intelligence.list_artifacts(limit=100), [], mode_id='claim_tracking',
        focus='solar subsidies', contract={'node_types': ['tracked_claim', 'supporting_claim', 'evidence'],
                                         'root_roles': ['tracked_claim']})
    assert not any(node['analysis_role'] == 'supporting_claim' for node in graph['entities'])
    root = next(node for node in graph['entities'] if node['analysis_role'] == 'tracked_claim')
    assert root['grounding'] == 'user_input'
    assert root['argument_unit_id'] is None
    assert root['evidence_ids'] == []
    assert graph['quality']['unmapped_proposition_count'] == 2
    assert graph['quality']['limited_coverage']


def test_evidence_packet_ranking_never_reclassifies_background_or_canonical_roles():
    from core.services.intelligence.analysis_evidence_scoring import score_evidence_candidate
    for role in ('unknown', 'evidence', 'methodology'):
        _, suggested, _ = score_evidence_candidate(
            {'exact_text': 'However the method remains open for public inspection.',
             'metadata': {'class_label': role}}, focus_overlap=1, mode_overlap=1,
            contract_overlap=0, method_intent=True)
        assert suggested == role


def test_deliberate_model_abstention_and_source_change_do_not_waste_a_repair(corpus):
    pm, _ = corpus
    graph = baseline(pm)
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(
        graph, {'updates': [], 'x': []}, mode_id='argument_map', focus='', contract={})
    assert not result['diagnostics']['needs_repair']
    assert result['quality']['origin'] == 'deterministic_baseline'
    pm.db_intelligence.mark_artifact_ids_status(['sentence:a'], 'superseded')
    result = AnalysisBaselinePatchService(pm.db_intelligence).apply(
        graph, {'updates': [{'id': patch_node(graph)['id'], 'label': 'Stale title edit'}]},
        mode_id='argument_map', focus='', contract={})
    assert result['diagnostics']['source_refresh_required']
    assert not result['diagnostics']['needs_repair']


def test_role_diversity_preferences_cannot_exceed_template_node_cap(corpus):
    graph = GroundedArgumentGraphService().build(
        corpus[0].db_intelligence.list_artifacts(limit=100), [], mode_id='argument_map',
        contract={'min_proposition_nodes': 1, 'max_proposition_nodes': 1})
    assert graph['quality']['proposition_count'] == 1


def test_reviewed_unit_counterevidence_is_available_to_canonical_evidence_packets(corpus):
    pm, artifacts = corpus
    identity = artifacts.link_artifacts('unit:d', 'unit:a', 'refutes', evidence_artifact_ids=['sentence:d'])
    assertion = pm.db_intelligence.list_edge_assertions(identity)[0]
    artifacts.set_edge_assertion_review_state(assertion['assertion_id'], 'verified')
    packet = AnalysisEvidencePreparationService(pm, artifacts).prepare(
        mode_id='argument_map', focus='solar subsidies', source_ids=['s1'])
    assert 'sentence:d' in packet['alias_to_artifact_id'].values()
    assert packet['focus_eligibility']['reviewed_context_count'] == 1
