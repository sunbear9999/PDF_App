"""Grounded analysis must remain scoped, honest, revision-aware and directional."""

import pytest

from core.models.analysis_focus import focus_rows
from core.models.analysis_relations import directed_relation, normalize_analysis_relation
from core.models.intelligence_models import ArtifactRecord
from core.services.intelligence.analysis_grounding import AnalysisEvidenceScope, artifact_snapshot
from core.services.intelligence.artifact_service import ArtifactService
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
