"""Ship 4 canvas: argument focus, board health, section outline, stale/superseded, Connect tool, gap to-do."""
import json
import pathlib

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView

from core.ontology import rollup_contract as C
from core.ontology.registry import OntologyRegistry
from core.ontology.rollups import cutoff_key
from core.registries import build_default_workspace_node_type_registry
from core.services.knowledge import board_health
from core.services.knowledge.graph_analysis_service import GraphAnalysisService
from core.models.workspace_models import WorkspaceModel
from core.utils.workspace_utils import edge_model_from_edge, node_model_from_node
from gui.workspace import argument_focus, board_health_dialog, board_tools, section_outline, type_pickers
from gui.workspace.connect_tool import ConnectTool
from gui.workspace.workspace_items import Edge, Node


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class _Signal:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class FakeBus:
    def __init__(self):
        self.status_message_requested = _Signal()
        self.workspace_action_requested = _Signal()
        self.essay_action_requested = _Signal()


class BoardView(QGraphicsView):
    """A real QGraphicsView with just what the Ship 4 helpers use."""

    def __init__(self):
        self.scene_obj = QGraphicsScene()
        super().__init__(self.scene_obj)
        self.bus = FakeBus()
        self._ctx = type("Ctx", (), {"ontology_registry": OntologyRegistry(), "bus": self.bus,
                                     "citation_manager": None})()
        self.workspace_node_types = build_default_workspace_node_type_registry()
        self.nodes, self.edges = {}, []
        self.undo_points = 0
        self.connecting_node = None
        self.resize(900, 700)
        self.scene_obj.setSceneRect(-200, -200, 1400, 1000)

    def save_state_for_undo(self):
        self.undo_points += 1

    def _emit_edge_added(self, *_):
        pass

    def _mark_workspace_dirty(self, autosave=False):
        pass

    def _finish_connection_cleanup(self):
        self.connecting_node = None

    def _refresh_graph_annotations(self):
        model = WorkspaceModel(workspace_id=1, nodes=[node_model_from_node(n, 1) for n in self.nodes.values()],
                               edges=[edge_model_from_edge(e) for e in self.edges])
        facts = GraphAnalysisService(self._ctx.ontology_registry).analyze_workspace(model)
        for node_id, node in self.nodes.items():
            if node_id in facts:
                node.entity_properties["computed_metrics"] = dict(facts[node_id].metrics)
        argument_focus.apply_opacity(self)


def _card(view, node_id, entity_type, x=0, y=0, **props):
    registry = view._ctx.ontology_registry
    note = props.pop("note", None) or props.get("text") or props.get("title") or ""
    node = Node(node_id, "", note, "#334455", width=180, node_type_registry=view.workspace_node_types,
                ontology_registry=registry, entity_type=entity_type,
                entity_properties=registry.get_entity_blueprint(entity_type).build_default_properties(props))
    view.scene_obj.addItem(node)
    node.setPos(x, y)
    view.nodes[node_id] = node
    return node


def _link(view, source, target, relation_type, **props):
    edge = Edge(source, target, relation_type.split(".")[-1], relation_type=relation_type, relation_properties=props)
    view.scene_obj.addItem(edge)
    view.edges.append(edge)
    return edge


def _argument(view):
    """claim <- q1 (supports), claim <- counter (contradicts) <- q2 (supports); stray quote; section."""
    claim = _card(view, "claim", "entity.claim", 0, 0, text="Models generalise", source_id="")
    q1 = _card(view, "q1", "entity.quote", -300, 0, exact_text="Score rose", source_id="docA", source_title="A.pdf")
    counter = _card(view, "counter", "entity.claim", 300, 0, text="Data leaked", argument_role="counterargument")
    q2 = _card(view, "q2", "entity.quote", 600, 0, exact_text="Overlap found", source_id="docB", source_title="B.pdf")
    stray = _card(view, "stray", "entity.quote", 0, 400, exact_text="Unrelated")
    _link(view, q1, claim, "relation.supports")
    _link(view, counter, claim, "relation.contradicts")
    _link(view, q2, counter, "relation.supports")
    view._refresh_graph_annotations()
    return claim, q1, counter, q2, stray


def test_contributors_metric_lists_the_cards_behind_each_badge(app):
    view = BoardView()
    claim, *_ = _argument(view)
    contributors = claim.entity_properties["computed_metrics"][C.METRIC_CONTRIBUTORS]
    assert contributors["for"] == ["q1"] and contributors["against"] == ["q2"] and contributors["via"] == ["counter"]


def test_argument_tree_fades_everything_else_and_esc_clears(app):
    view = BoardView()
    claim, q1, counter, q2, stray = _argument(view)
    assert argument_focus.show_tree(view, claim) == 4
    assert stray.opacity() == pytest.approx(argument_focus.FADED) and claim.opacity() == 1.0
    assert all(edge.opacity() == 1.0 for edge in view.edges)
    assert board_tools.escape(view) and argument_focus.active(view) is None
    assert stray.opacity() == 1.0
    assert not board_tools.escape(view)  # nothing left for Esc to do


def test_badge_click_focuses_its_contributors(app):
    view = BoardView()
    claim, q1, counter, q2, stray = _argument(view)
    assert argument_focus.badge_ids(claim, C.METRIC_AGAINST) == {"claim", "q2", "counter"}
    assert argument_focus.focus_badge(view, claim, C.METRIC_FOR) == 3  # q1, plus the via card
    assert q1.opacity() == 1.0 and stray.opacity() == pytest.approx(argument_focus.FADED)


def test_superseded_cards_dim_and_benchmarks_go_stale(app):
    view = BoardView()
    old = _card(view, "old", "entity.benchmark", 0, 0, metric="MMLU", value="70", dataset_cutoff="2022-06")
    new = _card(view, "new", "entity.benchmark", 300, 0, metric="MMLU", value="80", dataset_cutoff="2024")
    _link(view, new, old, "relation.supersedes")
    view._refresh_graph_annotations()
    metrics = old.entity_properties["computed_metrics"]
    assert metrics[C.METRIC_SUPERSEDED_BY] and "2024" in metrics[C.METRIC_STALE]
    assert not new.entity_properties["computed_metrics"].get(C.METRIC_STALE)
    assert old.opacity() == pytest.approx(argument_focus.SUPERSEDED) and new.opacity() == 1.0
    old.refresh_layout()
    assert any(row.get("text", "").startswith("Stale") for row in old._card_detail_placed)
    assert cutoff_key("2023") < cutoff_key("2023-04") < cutoff_key("2024-01-02") and cutoff_key("soon") is None


def test_board_health_lists_each_kind_of_issue(app):
    view = BoardView()
    claim, q1, counter, q2, stray = _argument(view)
    question = _card(view, "question", "entity.question", 0, 700, text="Why?")
    gap = _card(view, "gap", "entity.gap", 300, 700, description="No 2024 data", gap_kind="missing_data")
    critic = _card(view, "critic", "entity.claim", 600, 700, text="Sample is small")
    assumption = _card(view, "assume", "entity.assumption", 900, 700, condition_text="English only", status="violated")
    _link(view, gap, claim, "relation.blocks")
    _link(view, critic, claim, "relation.critiques")
    _link(view, assumption, claim, "relation.scopes")
    view._refresh_graph_annotations()
    report = {group["key"]: group["issues"] for group in board_health_dialog.run_checks(view)}
    # claim has docA directly and docB via the counterargument; counter has one source, critic none.
    assert {row["node_id"] for row in report["sources"]} == {"counter", "critic"}
    assert [row["node_id"] for row in report["critiques"]] == ["critic"]
    assert [row["node_id"] for row in report["assumptions"]] == ["assume"]
    assert [row["node_id"] for row in report["questions"]] == ["question"]
    assert [row["node_id"] for row in report["gaps"]] == ["gap"] and "claim" in report["gaps"][0]["focus_ids"]
    assert [row["node_id"] for row in report["quotes"]] == ["stray"]
    board_health_dialog.focus_issue(view, report["critiques"][0])
    assert argument_focus.active(view) == {"critic", "claim"} and critic.isSelected()


def test_board_health_rebuttal_and_resolution_clear_rows():
    def node(node_id, entity_type, **extra):
        return {"id": node_id, "entity_type": entity_type, "label": node_id, "properties": extra.pop("props", {}),
                "metrics": extra.pop("metrics", {}), "state": extra.pop("state", {})}
    nodes = [node("c", "entity.claim", metrics={C.METRIC_SOURCES: 3}),
             node("k", "entity.claim", metrics={C.METRIC_SOURCES: 2, C.METRIC_REBUTTALS: 1}),
             node("g", "entity.gap", props={"resolved": True}),
             node("p", "entity.quote", state={"preview": True})]
    relations = [{"source_id": "k", "target_id": "c", "relation_type": "relation.critiques", "properties": {}}]
    assert board_health.issue_count(board_health.check_board(nodes, relations)) == 0


def test_gap_todo_carries_steps_for_its_kind(app):
    view = BoardView()
    gap = _card(view, "gap", "entity.gap", description="No 2024 data", gap_kind="missing_data", priority="high")
    row = board_health.gap_issue(board_health_dialog.snapshot_nodes(view, [gap])[0])
    request = board_health_dialog.todo_request(view, row)
    assert request["kind"] == "claim" and request["link"]["ref"] == "node:gap"
    assert request["title"].startswith("Close gap") and request["steps"] == list(board_health.GAP_STEPS["missing_data"])
    assert "priority high" in request["note"]


def test_section_outline_orders_claims_with_strongest_evidence(app):
    view = BoardView()
    section = _card(view, "sec", "entity.section", 0, 0, title="Results")
    first = _card(view, "c1", "entity.claim", 300, 0, text="First point")
    second = _card(view, "c2", "entity.claim", 300, 200, text="Second point")
    weak = _card(view, "w", "entity.quote", 600, 0, exact_text="Weak support", source_title="W.pdf", page_number=3)
    strong = _card(view, "s", "entity.quote", 600, 200, exact_text="Strong support", source_title="S.pdf")
    _link(view, second, section, "relation.synthesizes", order=2)
    _link(view, first, section, "relation.synthesizes", order=1)
    _link(view, weak, first, "relation.supports", strength=0.2)
    _link(view, strong, first, "relation.supports", strength=0.9)
    view._refresh_graph_annotations()
    text = section_outline.to_markdown("Results", section_outline.outline_rows(view, section))
    assert text.index("First point") < text.index("Second point")
    assert text.index("Strong support") < text.index("Weak support") and "(W.pdf, p. 3)" in text
    assert "No supporting evidence" in text.split("Second point")[1]
    essay_id = section_outline.send_to_essay(view, section, essay_id="e1")
    intent, payload = view.bus.essay_action_requested.calls[-1]
    assert essay_id == "e1" and payload.title == "Outline: Results" and "<ol>" in payload.content


def _mouse(kind, view, scene_point, modifiers=Qt.KeyboardModifier.NoModifier):
    pos = QPointF(view.mapFromScene(scene_point))
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
    return QMouseEvent(kind, pos, pos, Qt.MouseButton.LeftButton, buttons, modifiers)


def _drag(view, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
    assert board_tools.mouse_press(view, _mouse(QEvent.Type.MouseButtonPress, view, start, modifiers))
    assert board_tools.mouse_move(view, _mouse(QEvent.Type.MouseMove, view, end, modifiers))
    return board_tools.mouse_release(view, _mouse(QEvent.Type.MouseButtonRelease, view, end, modifiers))


@pytest.fixture
def smart_connect_first(monkeypatch):
    menus = []

    def pick(view, rows):
        menus.append(rows)
        return rows[0][1], rows[0][2]
    monkeypatch.setattr(type_pickers, "pick_from_menu", pick)
    return menus


def test_connect_tool_drag_between_cards_makes_one_edge(app, smart_connect_first):
    view = BoardView()
    quote = _card(view, "q", "entity.quote", 0, 0, exact_text="Evidence")
    claim = _card(view, "c", "entity.claim", 400, 0, text="Claim")
    tool = ConnectTool.for_view(view)
    tool.set_enabled(True)
    assert view.dragMode() == QGraphicsView.DragMode.NoDrag
    _drag(view, quote.sceneBoundingRect().center(), claim.sceneBoundingRect().center())
    assert len(smart_connect_first) == 1 and len(view.edges) == 1 and view.undo_points == 1
    edge = view.edges[0]
    assert edge.source_node is quote and edge.dest_node is claim
    assert tool.arrow is None and tool.enabled  # the tool stays on for the next connection
    assert board_tools.escape(view) and not tool.enabled


def test_connect_tool_esc_and_empty_release_leave_nothing(app, smart_connect_first):
    view = BoardView()
    quote = _card(view, "q", "entity.quote", 0, 0, exact_text="Evidence")
    claim = _card(view, "c", "entity.claim", 400, 0, text="Claim")
    tool = ConnectTool.for_view(view)
    tool.set_enabled(True)
    board_tools.mouse_press(view, _mouse(QEvent.Type.MouseButtonPress, view, quote.sceneBoundingRect().center()))
    board_tools.mouse_move(view, _mouse(QEvent.Type.MouseMove, view, claim.sceneBoundingRect().center()))
    assert tool.arrow is not None and tool.arrow.snapped
    assert board_tools.escape(view) and tool.arrow is None and tool.enabled
    _drag(view, quote.sceneBoundingRect().center(), QPointF(200, 600))
    assert view.edges == [] and view.undo_points == 0 and smart_connect_first == []
    assert len([item for item in view.scene_obj.items() if item.__class__.__name__ == "_LiveArrow"]) == 0


def test_alt_drag_from_card_edge_connects_once_without_the_tool(app, smart_connect_first):
    view = BoardView()
    quote = _card(view, "q", "entity.quote", 0, 0, exact_text="Evidence")
    claim = _card(view, "c", "entity.claim", 400, 0, text="Claim")
    tool = ConnectTool.for_view(view)
    rect = quote.sceneBoundingRect()
    middle = rect.center()
    assert not board_tools.mouse_press(view, _mouse(QEvent.Type.MouseButtonPress, view, middle,
                                                    Qt.KeyboardModifier.AltModifier))  # Alt in the middle still pans
    edge_point = QPointF(rect.right() - 3, rect.center().y())
    _drag(view, edge_point, claim.sceneBoundingRect().center(), Qt.KeyboardModifier.AltModifier)
    assert len(view.edges) == 1 and not tool.enabled
    assert not board_tools.mouse_press(view, _mouse(QEvent.Type.MouseButtonPress, view, middle))


def test_every_ship4_action_has_a_keyspec_and_help_topic():
    from gui.managers.workspace_notes_key_specs import _SPECS
    ids = {row[0] for row in _SPECS}
    assert {"workspace.connect_tool", "workspace.board_health", "workspace.argument_tree",
            "workspace.clear_focus"} <= ids
    topics = json.loads(pathlib.Path("core/help/content/help_topics.json").read_text())
    rows = topics if isinstance(topics, list) else topics.get("topics", list(topics.values()))
    text = json.dumps(rows)
    for phrase in ("Board Health", "Argument Tree", "Connect tool", "Copy Outline with Citations", "Stale"):
        assert phrase in text, phrase
