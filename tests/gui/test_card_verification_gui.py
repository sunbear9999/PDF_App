"""Which cards ask to be verified, and the button and right-click action that do it."""
import gc
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QMenu

from core.services.gui_bridge import workspace_annotation_service as annotations
from gui.workspace import card_verification
from gui.workspace.evidence_finder import EvidenceFinder
from gui.workspace.workspace_items import Node
from gui.workspace.workspace_view import WorkspaceView
from test_workspace_evidence_toolbar_gui import BoardView


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    return existing if isinstance(existing, QApplication) else QApplication([])


@pytest.fixture
def view(app):
    board = BoardView()
    board.stored, board.sent = [], []
    board._pm = lambda: SimpleNamespace(set_node_verification=lambda *args: board.stored.append(args))
    board._emit_node_updated = lambda *args: board.sent.append(args)
    yield board
    board.nodes.clear()
    board.edges.clear()
    board.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()


def put(view, identity, **values):
    node = Node(identity, "", "text", ontology_registry=view._ctx.ontology_registry, **values)
    view.scene_obj.addItem(node)
    view.nodes[identity] = node
    return node


def test_unverified_cards_have_a_button_whatever_made_them(view):
    mine, ai = put(view, "mine"), put(view, "ai", node_origin="ai")
    found = put(view, "found", entity_state={"is_verified": False, "ai_generated": False, "origin": "find_evidence"})
    assert mine.is_verified and "entity.verify" not in mine.toolbar_buttons
    for node in (ai, found):
        assert not node.is_verified and node.toolbar_buttons["entity.verify"].text() == "Verify"


def test_the_button_sends_one_request(view, monkeypatch):
    ai, asked = put(view, "ai", node_origin="ai"), []
    monkeypatch.setattr(ai, "bus", SimpleNamespace(workspace_action_requested=SimpleNamespace(
        emit=lambda intent, payload: asked.append((intent.name, payload.node_id)))))
    ai.toolbar_buttons["entity.verify"].click()
    assert asked == [("NODE_VERIFY_TOGGLE", "ai")]


def test_right_click_verifies_the_selection_in_one_undo_step(view):
    nodes = [put(view, "mine"), put(view, "a", node_origin="ai"), put(view, "b", node_origin="ai")]
    menu = QMenu()
    card_verification.add_menu_item(menu, view, nodes[:1])
    assert not menu.actions()
    card_verification.add_menu_item(menu, view, nodes)
    (action,) = menu.actions()
    assert action.text() == "Mark 2 Cards as Verified"
    action.trigger()
    assert all(node.is_verified and not node.should_show_verify_action() for node in nodes)
    assert view.undo_points == 1 and view.stored == [("a", True), ("b", True)]
    assert nodes[1].entity_state["ai_generated"] is True          # still known to come from an AI tool
    assert card_verification.verify(view, nodes) == 0 and view.undo_points == 1


@pytest.mark.parametrize("tool, verified, ai", [("", True, False), ("assistant", False, True), ("retrieval", False, False)])
def test_highlights_are_verified_and_suggested_notes_are_not(monkeypatch, tool, verified, ai):
    monkeypatch.setattr(annotations, "suggested_by", lambda *_: tool)
    service = annotations.WorkspaceAnnotationService(SimpleNamespace(project_manager=None))
    node = service.node_model_from_annotation({"id": "LinkedNote|1", "text_content": "Quote", "source_id": "s"}, 1)
    assert (bool(node.is_verified), node.entity_state["ai_generated"]) == (verified, ai)


def test_find_evidence_quotes_wait_for_the_user(view):
    target = put(view, "claim", entity_type="entity.claim")
    finder = EvidenceFinder.for_view(view)
    node = finder._make_quote(target, {"artifact_id": "s1", "artifact_type": "sentence", "text": "It fell 12%.",
                                       "source_id": "src", "locator": {"page": 1}})
    assert not node.is_verified and "entity.verify" in node.toolbar_buttons


@pytest.mark.parametrize("extra, verified", [({}, False), ({"ai_generated": False}, True), ({"registered_types": True}, True)])
def test_imported_graphs_are_unverified_only_when_an_ai_made_them(view, extra, verified):
    job = {"registered_types": bool(extra.get("registered_types")), "cx": 0, "cy": 0, "radius": 1,
           "ai_generated": bool(extra.get("ai_generated", not extra.get("registered_types")))}
    view.workspace_actions = None
    WorkspaceView._import_graph_entity(view, {"id": "x", "type": "entity.source", "text": "Paper"}, 0, 1, job, {})
    assert view.nodes["x"].is_verified is verified
