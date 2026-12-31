"""Both workspace import paths preserve directed semantics and grounding state."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from gui.workspace.workspace_view import WorkspaceView


def relation():
    return {'id': 'edge', 'source': 'claim', 'target': 'evidence',
            'type': 'relation.supported_by', 'label': 'supported by',
            'evidence_ids': ['sentence:1'], 'grounding': 'model_proposal',
            'suggested': True, 'review_state': 'unreviewed', 'explanation': 'Specific evidence for this claim.'}


def test_inactive_workspace_bulk_import_flips_inverse_edges_and_keeps_proposal_state():
    service = MagicMock()
    view = SimpleNamespace(workspace_service=service)
    job = {'entities': [{'id': 'claim', 'type': 'entity.claim', 'text': 'A claim'},
                        {'id': 'evidence', 'type': 'entity.evidence', 'exact_text': 'Source quote'}],
           'relations': [relation()], 'node_count': 2, 'cx': 0, 'cy': 0, 'radius': 100}
    WorkspaceView._persist_graph_to_inactive_workspace(view, job, 'board')
    delta = service.sync_delta.call_args.args[0]
    edge = delta.edges[0]
    assert (edge.source, edge.target, edge.relation_type) == ('evidence', 'claim', 'relation.supports')
    assert edge.label == 'supports'
    assert edge.relation_properties['grounding'] == 'model_proposal'
    assert edge.relation_properties['suggested']
    assert not edge.relation_state['is_verified']


def test_visible_workspace_import_uses_same_normalization_and_preserves_reviewed_assertions():
    view = SimpleNamespace(nodes={'claim': object(), 'evidence': object()}, edges=[], scene_obj=MagicMock())
    reviewed = {**relation(), 'grounding': 'reviewed_assertion', 'suggested': False,
                'review_state': 'verified', 'assertion_ids': ['assertion:1']}
    with patch('gui.workspace.workspace_view.Edge') as factory:
        WorkspaceView._import_graph_relation(view, reviewed, {})
    assert factory.call_args.args[:2] == (view.nodes['evidence'], view.nodes['claim'])
    assert factory.call_args.kwargs['relation_type'] == 'relation.supports'
    assert factory.call_args.kwargs['relation_state']['is_verified']
    assert factory.call_args.kwargs['relation_properties']['assertion_ids'] == ['assertion:1']
