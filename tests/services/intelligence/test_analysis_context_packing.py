"""Whole source evidence and the exact supplied endpoint scope survive model budgets."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from core.engine.action_model import ActionStep
from core.engine.default_blueprints import DefaultBlueprints
from core.engine.master_runner import MasterActionRunner
from core.engine.steps.intelligence_steps import GraphEnrichmentValidateStep
from core.engine.steps.llm_query_step import LLMQueryStep
from core.models.intelligence_models import ArtifactRecord
from core.plugins.plugin_step_protocol import StepContext
from core.prompt_manager import PromptManager
from core.registries.workflow_registry import build_default_blueprint_node_type_registry
from core.services.intelligence.analysis_evidence_preparation_service import AnalysisEvidencePreparationService
from core.services.intelligence.analysis_evidence_selection import rank_sections, select_quotes
from core.services.intelligence.analysis_model_context import build_analysis_context_items, supplied_analysis_scope
from core.utils.context_budget import fit_text_request
from core.utils.structured_context_budget import (
    pack_structured_context, supplied_context_items, valid_context_receipt,
)
from tests.services.intelligence.test_analysis_grounding import corpus, baseline, patch_node


def pack(items, *, limit=1800, query='Read these sources.', system='System', output=200):
    return pack_structured_context(query, items, system, context_limit=limit,
                                   output_limit=output, notice='Whole evidence groups were omitted.')


def test_atomic_packing_preserves_unicode_exact_text_and_stable_ids_and_skips_oversized_items():
    text = 'Unchanged é漢字\nquotation {analysis_focus} and "braces". '
    items = [{'id': 'q1', 'x': 'huge' * 2000}, {'id': 'q2', 'x': text},
             {'id': 'q3', 'x': 'too large' * 2000}, {'id': 'q4', 'x': text}]
    before = deepcopy(items)
    query, notice, receipt = pack(items)
    rendered = json.loads(query.split('\n\n', 1)[1])['context_items']
    assert rendered == [items[1], items[3]]
    assert notice and receipt['selected_indices'] == [1, 3]
    assert receipt['omitted_count'] == 2
    assert supplied_context_items(items, receipt) == rendered
    assert items == before
    assert not fit_text_request(query, 'System\n\n' + notice,
                                context_limit=1800, output_limit=200)[1]


def test_full_fit_has_no_notice_and_tiny_budget_never_truncates_fixed_instructions():
    items = [{'id': 'q1', 'x': 'évidence'}]
    _, notice, receipt = pack(items)
    assert notice == '' and receipt['selected_indices'] == [0]
    with pytest.raises(ValueError, match='fixed instructions'):
        pack(items * 3, limit=700, query='Fixed instructions ' * 40)
    with pytest.raises(ValueError, match='system prompt'):
        pack(items, limit=700, system='System too large ' * 100)


@pytest.mark.parametrize('items', [None, {}, ['not an object']])
def test_invalid_context_is_explicitly_refused(items):
    with pytest.raises(ValueError, match='list of JSON objects'):
        pack(items)


@pytest.mark.parametrize('value', [float('nan'), float('inf'), float('-inf')])
def test_non_json_numbers_are_not_serialized_as_evidence(value):
    with pytest.raises(ValueError):
        pack([{'x': value}])


@pytest.mark.parametrize('corruption', ['digest', 'boolean_index', 'duplicate_index', 'out_of_range'])
def test_invalid_or_changed_receipts_cannot_authorize_evidence(corruption):
    items = [{'id': 'q1', 'x': 'Source text'}]
    receipt = pack(items)[2]
    if corruption == 'digest':
        items[0]['x'] = 'Changed source text'
    else:
        receipt['selected_indices'] = {'boolean_index': [True], 'duplicate_index': [0, 0],
                                       'out_of_range': [1]}[corruption]
    assert not valid_context_receipt(items, receipt)
    assert supplied_context_items(items, receipt) == []


def test_preparation_honors_small_limits_and_keeps_full_verbatim_source_passages(corpus):
    pm, artifacts = corpus
    text = 'Solar subsidies  include\n' + 'important exact source evidence ' * 24 + '{analysis_focus}.'
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id='sentence:verbatim', source_id='s1', artifact_type='sentence', exact_text=text,
        section_path=['Solar subsidies'], metadata={'class_label': 'methodology'}))
    result = AnalysisEvidencePreparationService(pm, artifacts).prepare(
        mode_id='argument_map', focus='solar subsidies method', source_ids=['s1'],
        max_sections=1, quotes_per_section=1, max_quotes=1)
    assert result['section_count'] == result['selected_count'] == 1
    assert result['selected'][0]['artifact_id'] == 'sentence:verbatim'
    assert result['package']['sections'][0]['quotes'][0]['x'] == text
    assert set(result['artifact_snapshots']) == {'sentence:verbatim'}


def test_unsectioned_fill_uses_original_group_key_instead_of_colliding_clipped_headings():
    rows = [dict(artifact_id=f's{index}', source_id='s1', exact_text='A useful source sentence about solar subsidies.',
                 storage_ref_id=str(index)) for index in range(26)]
    ranked, _, intent = rank_sections(rows, [], {}, focus='', mode_id='argument_map', contract={})
    selected = select_quotes(ranked, ['s1'], max_sections=2, quotes_per_section=1,
                             max_quotes=4, method_intent=intent)
    assert len(selected) == 2
    assert [len(item['picks']) for item in selected] == [2, 2]
    assert len({candidate[1]['artifact_id'] for item in selected for candidate in item['picks']}) == 4


def test_optional_retrieval_cannot_turn_non_source_artifacts_into_quotation_evidence(corpus):
    pm, artifacts = corpus
    pm.db_intelligence.upsert_artifact(ArtifactRecord(
        artifact_id='entity:leaked', source_id='s1', artifact_type='entity',
        exact_text='Solar subsidies entity labels are not source quotations.'))
    retrieval = SimpleNamespace(build_plan=lambda *args, **kwargs: None,
                                retrieve=lambda plan: [SimpleNamespace(artifact_id='entity:leaked', score=100)])
    result = AnalysisEvidencePreparationService(pm, artifacts, retrieval).prepare(
        mode_id='argument_map', focus='solar subsidies', source_ids=['s1'])
    assert 'entity:leaked' not in result['alias_to_artifact_id'].values()


def model_fixture(pm, artifacts):
    graph = baseline(pm)
    evidence = AnalysisEvidencePreparationService(pm, artifacts).prepare(
        mode_id='argument_map', focus='', source_ids=['s1'])
    items = build_analysis_context_items(graph, evidence)
    return graph, evidence, items


def test_dependent_quotes_and_nodes_are_one_atomic_group_and_absent_proof_hides_only_model_nodes(corpus):
    pm, artifacts = corpus
    graph, evidence, _ = model_fixture(pm, artifacts)
    claim = patch_node(graph)
    claim['evidence_ids'] = ['sentence:a', 'sentence:b']
    items = build_analysis_context_items(graph, evidence)
    group = next(item for item in items if claim['id'] in {node['id'] for node in item['nodes']})
    aliases = {quote['q'] for section in group['sections'] for quote in section['quotes']}
    assert len(aliases) == 2
    for node in group['nodes']:
        assert set(node['q']) <= aliases
    incomplete = {**evidence, 'selected': [row for row in evidence['selected'] if row['artifact_id'] != 'sentence:b']}
    packed = build_analysis_context_items(graph, incomplete)
    assert claim['id'] not in {node['id'] for item in packed for node in item['nodes']}
    assert claim in graph['entities']  # Local baseline is untouched.


def validation_context(pm, graph, evidence, items, indices):
    receipt = pack(items, limit=50000)[2]
    receipt.update(selected_indices=indices, selected_count=len(indices), total_count=len(items),
                   omitted_count=len(items) - len(indices), context_key='analysis_model_context_items')
    state = dict(analysis_mode_id='argument_map', allowed_source_ids=['s1'], analysis_graph_contract={},
                 analysis_evidence_aliases=evidence['alias_to_artifact_id'],
                 analysis_evidence_snapshots=evidence['artifact_snapshots'],
                 analysis_model_context_items=items, llm_context_receipts={'model_raw': receipt})
    return StepContext(project_manager=pm, state=state)


def validate(context, graph, patch):
    result = GraphEnrichmentValidateStep().execute(context, dict(
        graph={'argument_baseline': graph}, enrichment=patch, attempt='repair',
        packing_receipt_key='model_raw'))
    return json.loads(result.raw_value)


def test_validator_rejects_unsent_endpoints_and_preserves_all_untouched_baseline_nodes(corpus):
    pm, artifacts = corpus
    graph, evidence, items = model_fixture(pm, artifacts)
    context = validation_context(pm, graph, evidence, items, [])
    node = patch_node(graph)
    result = validate(context, graph, {'u': [{'i': node['id'], 'l': 'Unseen source correction'}], 'x': []})
    assert {node['id'] for node in result['entities']} == {node['id'] for node in graph['entities']}
    assert result['rejected_proposals'][0]['reason'] == 'node_not_supplied_to_model'
    assert result['quality']['context_packing']['omitted_count'] == len(items)
    assert result['quality']['context_packing']['receipt_valid']


def test_model_context_scope_is_attempt_specific_and_legacy_full_graph_cannot_bypass_it(corpus):
    pm, artifacts = corpus
    graph, evidence, items = model_fixture(pm, artifacts)
    context = validation_context(pm, graph, evidence, items, list(range(len(items))))
    aliases, nodes, diagnostics = supplied_analysis_scope(context.state, 'model_raw')
    assert aliases and nodes and diagnostics['receipt_valid']
    assert supplied_analysis_scope(context.state, 'missing_repair_receipt')[:2] == ({}, set())
    result = validate(context, graph, {'n': [{'i': 'invented', 'r': 'claim', 's': 'Fabrication'}]})
    assert all(node['id'] != 'invented' for node in result['entities'])
    assert result['rejected_proposals'][0]['reason'] == 'updates_must_be_a_list'
    context.state['analysis_model_context_items'][0]['id'] = 'modified'
    assert supplied_analysis_scope(context.state, 'model_raw')[:2] == ({}, set())


def test_relation_with_omitted_quotation_is_rejected_even_when_both_endpoints_were_supplied(corpus):
    pm, artifacts = corpus
    graph, evidence, items = model_fixture(pm, artifacts)
    claim, proof = patch_node(graph), patch_node(graph, 'unit:c')
    indices = [index for index, item in enumerate(items)
               if {claim['id'], proof['id']} & {node['id'] for node in item['nodes']}]
    context = validation_context(pm, graph, evidence, items, indices)
    omitted = next(alias for alias, identity in evidence['alias_to_artifact_id'].items() if identity == 'sentence:b')
    result = validate(context, graph, {'u': [], 'x': [dict(
        a=proof['id'], b=claim['id'], r='supports', q=[omitted],
        why='This quotation provides measured evidence for the stated claim.')]})
    assert result['rejected_proposals'][0]['reason'] == 'relation_requires_supplied_evidence_aliases'
    assert not result['suggested_relations']


def test_llm_step_traces_only_sent_artifacts_and_leaves_quotes_opaque():
    calls = []
    llm = SimpleNamespace(query=lambda **kwargs: calls.append(kwargs) or 'answer')
    items = [dict(id='large', artifact_input_ids=['omitted'], x='X' * 20000),
             dict(id='small', artifact_input_ids=['supplied'], x='{analysis_focus} é漢字\nexact')]
    step = ActionStep(step_id='answer', step_type='LLM_QUERY', output_key='model_raw',
                      llm_options={'num_ctx': 2048, 'num_predict': 512})
    ctx = StepContext(llm_manager=llm, state={'items': items, 'analysis_focus': 'MUST NOT SUBSTITUTE',
                                           'analysis_evidence_aliases': {'q1': 'omitted', 'q2': 'supplied'}})
    ctx._step_proxy = step
    result = LLMQueryStep().execute(ctx, {'query': 'Read.', 'context_items_key': 'items'})
    assert len(calls) == 1
    trace = next(event.payload for event in result.system_events if event.event_type == 'prompt_trace')
    assert trace['artifact_input_ids'] == ['supplied']
    assert trace['query'] == calls[0]['question']
    assert '{analysis_focus}' in calls[0]['question']
    assert 'MUST NOT SUBSTITUTE' not in calls[0]['question']
    receipt = result.state_updates['llm_context_receipts']['model_raw']
    assert receipt['selected_indices'] == [1]
    assert trace['llm_options']['context_packing'] == receipt
    assert 'llm_context_receipts' not in ctx.state


def test_registered_analysis_steps_bind_each_attempt_to_its_own_packing_receipt():
    blueprint = DefaultBlueprints.get_intelligence_mode_graph_blueprint()
    initial = next(step for step in blueprint.steps if step.step_id == 'build_mode_graph')
    validator = next(step for step in blueprint.steps if step.step_id == 'hydrate_mode_graph')
    branch = next(step for step in blueprint.steps if step.step_type == 'BRANCH')
    repair, repair_validator = branch.if_true[:2]
    for generation, validation in ((initial, validator), (repair, repair_validator)):
        assert generation.inputs['context_items_key'] == 'analysis_model_context_items'
        assert validation.inputs['packing_receipt_key'] == generation.output_key
        assert 'deterministic_graph_context' not in generation.inputs['query']
        assert 'deterministic_argument_baseline_context' not in generation.inputs['query']
        for key in generation.required_prompt_keys:
            assert key in PromptManager.DEFAULT_PROMPTS


def test_registered_workflow_repairs_malformed_patch_with_independent_receipts_and_keeps_baseline(corpus):
    pm, artifacts = corpus
    literal = 'Solar subsidies {analysis_focus} justify an exact {selected_model} quotation with evidence and reasoning.'
    pm.db_intelligence.upsert_artifacts([
        ArtifactRecord(artifact_id='sentence:literal', source_id='s1', artifact_type='sentence', exact_text=literal,
                       metadata={'class_label': 'reasoning', 'class_confidence': .99}),
        ArtifactRecord(artifact_id='unit:literal', source_id='s1', artifact_type='argument_unit', exact_text=literal,
                       parent_artifact_id='sentence:literal', metadata={'argument_role': 'reasoning'}),
    ])
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return 'malformed response' if len(calls) == 1 else '{"t":"Analysis","u":[],"x":[]}'

    blueprint = DefaultBlueprints.get_intelligence_mode_graph_blueprint()
    blueprint.steps = blueprint.steps[1:]  # Existing artifacts: projection → model → BRANCH repair → persistence.
    prompts = SimpleNamespace(get_prompt=lambda key: PromptManager.DEFAULT_PROMPTS.get(key, ''))
    runner = MasterActionRunner(
        blueprint, dict(selected_model='test-local', source_id='s1', allowed_source_ids=['s1'],
                        analysis_mode_id='argument_map', analysis_mode_label='Argument Map',
                        analysis_focus='', analysis_graph_contract={}, analysis_allow_repair=True,
                        params_hash='atomic-context-test', doc_hash='source-revision'),
        project_manager=pm, artifact_service=artifacts, prompt_manager=prompts,
        llm_manager=SimpleNamespace(query=generate), node_type_registry=build_default_blueprint_node_type_registry())
    runner._execute_step_list(blueprint.steps)
    assert len(calls) == len(runner.prompt_trace.calls) == 2
    receipts = runner.state['llm_context_receipts']
    assert set(receipts) == {'mode_graph_raw', 'mode_graph_repair_raw'}
    final = runner.state['validated_mode_graph']
    baseline_graph = runner.state['deterministic_graph_output']['argument_baseline']
    assert final['entities'] == baseline_graph['entities']
    assert final['quality']['origin'] == 'deterministic_baseline'
    assert final['quality']['repair_attempted'] and not final['diagnostics']['needs_repair']
    assert next(node['text'] for node in final['entities'] if node.get('argument_unit_id') == 'unit:literal') == literal
    saved = runner.state['analysis_result_envelope']['output']
    assert next(node['text'] for node in saved['entities'] if node.get('argument_unit_id') == 'unit:literal') == literal
    for call, trace in zip(calls, runner.prompt_trace.calls):
        assert trace.query == call['question'] and trace.system_prompt == call['custom_system_prompt']
        context = json.loads('{"context_items":' + call['question'].split('\n\n{"context_items":', 1)[1])
        assert isinstance(context['context_items'], list)
        assert trace.llm_options['context_packing']['method'] == 'utf8_estimate_atomic_v1'
