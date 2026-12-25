"""Live contract, scope, prerequisite and cache seams share one interpretation."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.models.intelligence_models import ArtifactRecord
from core.models.analysis_contract import normalize_graph_contract
from core.models.analysis_requirements import normalize_requirements
from core.ontology.registry import OntologyRegistry, EntityBlueprint
from core.registries.analysis_mode_registry import AnalysisModeRegistry, AnalysisModeSpec, builtin_analysis_modes
from core.registries.blueprint_registry import build_default_blueprint_registry
from core.registries.workspace_registry import build_default_workspace_node_type_registry
from core.services.intelligence.analysis_contract_compiler import AnalysisContractCompiler
from core.services.intelligence.analysis_prerequisite_service import AnalysisPrerequisiteService
from core.services.intelligence.analysis_mode_service import AnalysisModeService
from core.services.intelligence.grounded_argument_graph_service import GroundedArgumentGraphService
from core.engine.steps.intelligence_steps import SourceStageStep
from core.plugins.plugin_step_protocol import StepContext
from tests.test_universal_intelligence_system import PM


@pytest.fixture(autouse=True)
def isolated_registry_contents(monkeypatch):
    # OntologyRegistry is intentionally global; unload probes must restore it.
    registry = OntologyRegistry()
    monkeypatch.setattr(registry, 'entities', dict(registry.entities))
    monkeypatch.setattr(registry, 'relations', dict(registry.relations))


@pytest.fixture
def compiler():
    return AnalysisContractCompiler()


def test_all_builtin_modes_compile_and_recompilation_is_idempotent(compiler):
    registry = AnalysisModeRegistry(compiler)
    for spec in builtin_analysis_modes():
        registry.register(spec)
        registered = registry.get(spec.id)
        if spec.result_kind in {'graph', 'composite'}:
            assert compiler.compile(registered.graph_contract) == registered.graph_contract
        assert registered.artifact_requirements == normalize_requirements(spec.artifact_requirements, spec.required_artifact_types)


def test_template_restricts_vocabulary_and_preserves_exact_quote_renderer(compiler):
    base = compiler.compile()
    result = compiler.compile(base, template={'node_types': ['entity.claim', 'entity.quote'],
                                              'relation_types': ['relation.supports']})
    assert result['node_types'] == ['claim', 'evidence']
    assert result['root_roles'] == ['claim']
    assert result['required_roles'] == ['claim', 'evidence']
    assert result['node_type_map']['evidence'] == 'entity.quote'
    assert result['workspace_type_map']['evidence'] == 'workspace.node.quote'
    assert result['relation_types'] == ['supports']
    assert compiler.compile(result) == result


@pytest.mark.parametrize('bad', [
    {'node_types': ['entity.unregistered']}, {'relation_types': ['relation.unknown']},
    {'node_types': []}, {'relation_types': []}, {'density': 'extraordinary'},
    {'min_proposition_nodes': True}, {'min_proposition_nodes': -1},
    {'min_proposition_nodes': 4.5}, {'min_proposition_nodes': '4'},
    {'max_nodes': 1}, {'max_proposition_nodes': 2}, {'max_evidence_nodes': 2},
    {'root_roles': ['unselected']}, {'required_roles': ['unselected']},
    {'require_connected': 'false'}, {'max_node': 36}, {'schema_version': 99},
    {'evidence_selection': {'max_quotes': 900}},
    {'node_type_map': {'claim': 'entity.evidence'}}, {'projection_strategy': 'guess_stance'},
])
def test_invalid_contracts_fail_with_actionable_errors(compiler, bad):
    with pytest.raises(ValueError):
        compiler.compile(bad)


def test_relation_endpoints_are_checked_even_when_relation_is_registered(compiler):
    with pytest.raises(ValueError, match='compatible endpoints'):
        compiler.compile(template={'node_types': ['entity.claim', 'entity.quote'],
                                   'relation_types': ['relation.reasons']})


def test_live_registry_changes_and_missing_workspace_renderer_are_rechecked():
    ontology, workspace = OntologyRegistry(), build_default_workspace_node_type_registry()
    ontology.register_entity(EntityBlueprint(type_key='entity.plugin_concept', display_name='Plugin concept', description='Test'))
    compiler = AnalysisContractCompiler(ontology, workspace)
    raw = {'node_types': ['entity.plugin_concept'], 'relation_types': ['part_of']}
    assert compiler.compile(raw)['node_type_map'] == {'plugin_concept': 'entity.plugin_concept'}
    del ontology.entities['entity.plugin_concept']
    with pytest.raises(ValueError, match='Unknown graph node'):
        compiler.compile(raw)
    workspace._types.pop('workspace.node.quote')
    with pytest.raises(ValueError, match='workspace renderer'):
        compiler.compile()


def test_one_invalid_saved_template_does_not_remove_valid_templates(compiler):
    registry = AnalysisModeRegistry(compiler)
    registry.sync_saved_templates([
        {'id': 'bad', 'node_types': ['entity.fake']},
        {'id': 'good', 'title': 'Quotes', 'node_types': ['entity.claim', 'entity.quote'],
         'relation_types': ['relation.supports']},
    ])
    assert 'bad' in registry.template_errors
    assert registry.get('custom:bad') is None
    assert registry.get('custom:good').graph_contract['node_type_map']['evidence'] == 'entity.quote'


@pytest.mark.parametrize('match,scope,ready', [
    ('any', 'selection', True), ('all', 'selection', True),
    ('any', 'each_source', True), ('all', 'each_source', False),
])
def test_explicit_all_any_and_per_source_requirements(match, scope, ready):
    pm = PM()
    for identity, source, kind in [('a', 's1', 'sentence'), ('b', 's2', 'entity')]:
        pm.db_intelligence.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id=source, artifact_type=kind))
    spec = AnalysisModeSpec('test', 'Test', '', artifact_requirements=[{
        'artifact_types': ['sentence', 'entity'], 'match': match, 'scope': scope}])
    result = AnalysisPrerequisiteService(pm).check(spec, {'allowed_source_ids': ['s1', 's2']})
    assert result['ready'] is ready
    if not ready:
        assert {tuple(item['source_ids']) for item in result['missing']} == {('s1',), ('s2',)}


def test_rejected_stale_and_orphan_artifacts_cannot_satisfy_prerequisites():
    pm = PM()
    for identity, status, review in [('a', 'stale', 'unreviewed'), ('b', 'complete', 'rejected')]:
        pm.db_intelligence.upsert_artifact(ArtifactRecord(artifact_id=identity, source_id='s1',
            artifact_type='sentence', status=status, review_state=review))
    pm.db_intelligence.upsert_artifact(ArtifactRecord(artifact_id='orphan', source_id='s1', artifact_type='argument_unit'))
    spec = AnalysisModeSpec('test', 'Test', '', artifact_requirements=[{
        'artifact_types': ['sentence', 'argument_unit'], 'match': 'any', 'scope': 'selection'}])
    assert not AnalysisPrerequisiteService(pm).check(spec, {'source_id': 's1'})['ready']


def test_readiness_reuses_category_specific_preparation_planner():
    pm = PM()
    planner = SimpleNamespace(resolve_analysis_stages=MagicMock(return_value=['transcript', 'claims']))
    spec = AnalysisModeSpec('test', 'Test', '', required_stages=['parsed_blocks', 'sections', 'claims'])
    result = AnalysisPrerequisiteService(pm, planner).check(spec, {'source_id': 's1'})
    assert result['required_stages_by_source']['s1'] == ['transcript', 'claims']
    assert {item['stage'] for item in result['missing']} == {'transcript', 'claims'}


def test_post_preparation_guard_prevents_inference_with_unmet_requirements():
    pm = PM()
    source = SimpleNamespace(ensure_analysis_artifacts=MagicMock(return_value={'prepared_count': 0}),
                             resolve_analysis_stages=lambda record, stages: stages)
    context = StepContext(project_manager=pm, source_intelligence_service=source, state={
        'source_id': 's1', 'analysis_prerequisites': {'required_stages': [], 'artifact_requirements': [
            {'artifact_types': ['sentence'], 'match': 'all', 'scope': 'each_source'}]}})
    with pytest.raises(ValueError, match='prerequisites remain unavailable'):
        SourceStageStep().execute(context, {'action': 'ensure_analysis', 'source_id': 's1', 'stages': ['sections']})
    source.ensure_analysis_artifacts.assert_called_once()


def test_run_and_cache_resolve_identical_trusted_state_and_ignore_forged_limits():
    pm, registry = PM(), AnalysisModeRegistry()
    registry.register(next(mode for mode in builtin_analysis_modes() if mode.id == 'argument_map'))
    bus = SimpleNamespace(workflow_action_requested=SimpleNamespace(emit=MagicMock()),
                          analysis_result_changed=SimpleNamespace(emit=MagicMock()))
    service = AnalysisModeService(registry, build_default_blueprint_registry(), pm, bus)
    params = {'source_id': 's1', 'doc_path': '/project/paper.pdf', 'analysis_allow_repair': True,
              'analysis_graph_contract': {'node_types': ['evil']},
              'analysis_model_call_budget': {'max_calls': 999}, 'params_hash': 'forged'}
    assert service.run('argument_map', params)['status'] == 'dispatched'
    initial = bus.workflow_action_requested.emit.call_args.args[1].initial_state
    assert initial['analysis_model_call_budget']['max_calls'] == 2
    assert 'evil' not in json.loads(initial['analysis_graph_contract'])['node_types']
    assert initial['params_hash'] != 'forged'
    output = {'output': {'quality': {'valid': True}}}
    pm.db_intelligence.save_analysis_run('argument_map', initial['params_hash'], initial['doc_hash'], output, 's1')
    assert service.get_cached('argument_map', params) == output
    assert service.run('argument_map', params)['status'] == 'cached'


def test_compiled_quote_type_reaches_baseline_without_relabelling_source_roles(compiler):
    contract = compiler.compile(template={'node_types': ['entity.claim', 'entity.quote'],
                                          'relation_types': ['relation.supports']})
    row = {'artifact_id': 'u', 'artifact_type': 'argument_unit', 'source_id': 's1',
           'exact_text': 'Solar subsidies increased adoption by twenty percent in this trial.',
           'metadata': {'argument_role': 'evidence', 'canonical_source_artifact_id': 's'}}
    graph = GroundedArgumentGraphService().build([row], [], mode_id='custom', contract=contract)
    assert graph['entities'][0]['type'] == 'entity.quote'
    assert graph['entities'][0]['analysis_role'] == 'evidence'
    assert graph['entities'][0]['node_type_id'] == 'workspace.node.quote'


def test_selected_template_requirements_drive_readiness_and_preparation_blueprint():
    pm, modes = PM(), AnalysisModeRegistry()
    modes.register(next(mode for mode in builtin_analysis_modes() if mode.id == 'argument_map'))
    bus = SimpleNamespace(workflow_action_requested=SimpleNamespace(emit=MagicMock()),
                          analysis_result_changed=SimpleNamespace(emit=MagicMock()))
    service = AnalysisModeService(modes, build_default_blueprint_registry(), pm, bus)
    params = {'source_id': 's1', 'doc_path': '/project/paper.pdf', 'analysis_template': {
        'required_stages': ['sections'], 'artifact_requirements': [
            {'artifact_types': ['sentence', 'entity'], 'match': 'all', 'scope': 'each_source'}]}}
    ready = service.readiness('argument_map', params)
    assert ready['required_stages_by_source']['s1'] == ['sections']
    assert ready['artifact_requirements'] == params['analysis_template']['artifact_requirements']
    assert service.run('argument_map', params)['status'] == 'dispatched'
    payload = bus.workflow_action_requested.emit.call_args.args[1]
    assert payload.blueprint.steps[0].inputs['stages'] == ['sections']
    assert payload.initial_state['analysis_prerequisites']['required_stages'] == ['sections']


def test_cancelled_dispatch_never_emits_a_workflow():
    modes = AnalysisModeRegistry()
    modes.register(AnalysisModeSpec('custom', 'Custom', '', result_kind='graph', execution_class='prepared_blueprint'))
    bus = SimpleNamespace(workflow_action_requested=SimpleNamespace(emit=MagicMock()),
                          analysis_result_changed=SimpleNamespace(emit=MagicMock()))
    service = AnalysisModeService(modes, build_default_blueprint_registry(), PM(), bus)
    assert service.run('custom', {'source_id': 's1'}, cancel_check=lambda: True)['status'] == 'cancelled'
    bus.workflow_action_requested.emit.assert_not_called()


def test_explicit_empty_preparation_does_not_trigger_hidden_full_ingestion():
    from core.services.intelligence.source_intelligence_service import SourceIntelligenceService
    from core.engine.default_blueprints import DefaultBlueprints
    blueprint = DefaultBlueprints.get_intelligence_mode_graph_blueprint(required_stages=[])
    assert blueprint.steps[0].inputs['stages'] == []
    pm = PM()
    scheduler = SimpleNamespace(run_stage_inline=MagicMock())
    service = SourceIntelligenceService(project_manager=pm, scheduler=scheduler)
    assert service.ensure_analysis_artifacts(['s1'], stages=[])['prepared_count'] == 0
    scheduler.run_stage_inline.assert_not_called()


def test_completed_empty_dates_pass_does_not_require_invented_date_observations():
    mode = next(mode for mode in builtin_analysis_modes() if mode.id == 'timeline')
    assert mode.required_artifact_types == []
    assert mode.artifact_requirements == []


def test_live_types_removed_after_registration_block_dispatch_and_cache_reads():
    modes = AnalysisModeRegistry()
    modes.register(AnalysisModeSpec('custom', 'Custom', '', result_kind='graph', execution_class='prepared_blueprint'))
    service = AnalysisModeService(modes, project_manager=PM())
    del modes.compiler.ontology.entities['entity.claim']
    assert not service.readiness('custom', {'source_id': 's1'})['ready']
    assert 'Unknown graph node' in service.run('custom', {'source_id': 's1'})['error']
    assert service.get_cached('custom', {'source_id': 's1'}) is None
