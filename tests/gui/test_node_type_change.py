"""Changing node type maps properties, keeps evidence, re-checks connections and is one undo step."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QGraphicsScene

from core.ontology.registry import OntologyRegistry
from core.ontology.type_conversion import convert
from core.registries import build_default_workspace_node_type_registry
from gui.workspace import node_type_change
from gui.workspace.workspace_items import Edge, Node


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class FakeView(QObject):
    def __init__(self):
        super().__init__()
        self._ctx = type("Ctx", (), {"ontology_registry": OntologyRegistry()})()
        self.scene_obj = QGraphicsScene()
        self.nodes, self.edges = {}, []
        self.workspace_node_types = build_default_workspace_node_type_registry()
        self.workspace_actions = None
        self.undo_points, self.updates = 0, []
        self._similarity_signature = None

    def save_state_for_undo(self):
        self.undo_points += 1

    def _refresh_graph_annotations(self):
        pass

    def _mark_workspace_dirty(self, autosave=False):
        pass

    def _emit_node_updated(self, node_id, changes):
        self.updates.append((node_id, changes))

    def _emit_edge_updated(self, edge_id, changes):
        self.updates.append((edge_id, changes))

    def _emit_edge_added(self, model):
        pass

    def delete_edge(self, edge):
        self.edges.remove(edge)

    def add(self, node):
        self.scene_obj.addItem(node)
        self.nodes[node.node_id] = node
        return node

    def connect(self, source, target, relation_type):
        edge = Edge(source, target, "", relation_type=relation_type)
        self.scene_obj.addItem(edge)
        self.edges.append(edge)
        return edge


def _node(view, node_id, entity_type, quote="", note="", **props):
    registry = view._ctx.ontology_registry
    blueprint = registry.get_entity_blueprint(entity_type)
    return view.add(Node(node_id, quote, note, "#334455", pdf_path=props.pop("pdf_path", None), highlight_id=props.pop("highlight_id", None),
                         node_type_registry=view.workspace_node_types, ontology_registry=registry, entity_type=entity_type,
                         entity_properties=blueprint.build_default_properties(props)))


def test_convert_round_trip_keeps_every_key():
    registry = OntologyRegistry()
    quote_props = {"exact_text": "Water boils at 100C", "page": 4, "source_id": "s1", "strength": 0.7, "custom": 1,
                   "computed_metrics": {"x": 1}}
    as_claim, legacy, dropped = convert(quote_props, "entity.evidence", "entity.claim", registry)
    assert as_claim["text"] == "Water boils at 100C" and as_claim["source_id"] == "s1"
    assert legacy["strength"] == 0.7 and "computed_metrics" in dropped and "computed_metrics" not in as_claim
    back, _legacy, _ = convert(as_claim, "entity.claim", "entity.evidence", registry)
    assert back["strength"] == 0.7 and back["exact_text"] == "Water boils at 100C" and back["custom"] == 1


def test_typed_text_becomes_non_verbatim_quote():
    props, _legacy, _ = convert({"text": "my paraphrase"}, "entity.claim", "entity.quote", OntologyRegistry())
    assert props["exact_text"] == "my paraphrase" and props["is_verbatim"] is False


def test_quote_to_claim_in_place_shows_the_quote_text_and_is_one_undo(app):
    view = FakeView()
    quote = _node(view, "q", "entity.quote", quote="Sea levels rose 20cm", pdf_path="/a.pdf", highlight_id="h1",
                  exact_text="Sea levels rose 20cm")
    assert node_type_change.apply_node_type(view, quote, "entity.claim", ask=lambda *_: pytest.fail("no prompt expected"))
    assert quote.entity_type == "entity.claim" and quote.note == "Sea levels rose 20cm"
    assert quote.node_type_id == "workspace.node.text" and quote.entity_properties["text"] == "Sea levels rose 20cm"
    assert view.undo_points == 1


def test_invalid_connections_can_be_demoted_or_cancelled(app):
    view = FakeView()
    question = _node(view, "Q", "entity.question", note="Why?")
    claim = _node(view, "C", "entity.claim", note="Because")
    edge = view.connect(claim, question, "relation.answers")
    assert not node_type_change.apply_node_type(view, claim, "entity.timeline_event", ask=lambda *_: None)
    assert claim.entity_type == "entity.claim" and view.undo_points == 0
    assert node_type_change.apply_node_type(view, claim, "entity.timeline_event", ask=lambda *_: "basic")
    assert edge.relation_type == "relation.basic"
    assert edge.relation_properties["legacy_properties"]["previous_relation_type"] == "relation.answers"
    assert view.undo_points == 1


def test_make_claim_from_quote_keeps_the_quote_and_links_it(app):
    view = FakeView()
    quote = _node(view, "q", "entity.quote", quote="Evidence text", pdf_path="/a.pdf", highlight_id="h1")
    claim = node_type_change.make_claim_from_quote(view, quote)
    assert quote.entity_type == "entity.quote" and claim.entity_type == "entity.claim"
    assert claim.note == "Evidence text"
    assert [(e.source_node, e.dest_node, e.relation_type) for e in view.edges] == [(quote, claim, "relation.supports")]
    assert view.undo_points == 1
