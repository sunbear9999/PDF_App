"""Whole source evidence and the exact supplied endpoint scope survive model budgets."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from core.engine.action_model import ActionStep
from core.engine.steps.llm_query_step import LLMQueryStep
from core.plugins.plugin_step_protocol import StepContext
from core.utils.context_budget import fit_text_request
from core.utils.structured_context_budget import (
    pack_structured_context, supplied_context_items, valid_context_receipt,
)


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
