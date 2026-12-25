"""Workspace toolbar hover labels, Jump to Source on chart cards, and the Find Evidence tool."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent
from PySide6.QtGui import QEnterEvent
from PySide6.QtCore import QPointF, QSize
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView, QHBoxLayout, QMenu, QPushButton, QWidget

from core.ontology.registry import OntologyRegistry
from core.registries import build_default_workspace_node_type_registry
from gui.components.dialogs.evidence_candidates_dialog import EvidenceCandidatesDialog
from gui.workspace import evidence_finder, source_jump, toolbar_buttons
from gui.icons import icon_name, with_icon
from gui.workspace.workspace_items import Node


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class BoardView(QGraphicsView):
    def __init__(self):
        self.scene_obj = QGraphicsScene()
        super().__init__(self.scene_obj)
        self._ctx = type("Ctx", (), {"ontology_registry": OntologyRegistry(), "bus": None})()
        self.workspace_node_types = build_default_workspace_node_type_registry()
        self.nodes, self.edges, self.undo_points, self.jumps = {}, [], 0, []

    def save_state_for_undo(self):
        self.undo_points += 1

    def _refresh_graph_annotations(self):
        pass

    def _mark_workspace_dirty(self, autosave=False):
        pass

    def _jump_to_node_source(self, node):
        self.jumps.append(node.node_id)


def _card(view, node_id, entity_type, **props):
    registry = view._ctx.ontology_registry
    pdf_path = props.pop("pdf_path", None)
    node = Node(node_id, props.get("exact_text", ""), props.get("text", ""), "#334455", width=180,
                node_type_registry=view.workspace_node_types, ontology_registry=registry, entity_type=entity_type,
                pdf_path=pdf_path,
                entity_properties=registry.get_entity_blueprint(entity_type).build_default_properties(props))
    view.scene_obj.addItem(node)
    view.nodes[node_id] = node
    return node


# -- toolbar ----------------------------------------------------------------------
def test_compact_row_same_size_buttons_and_hover_name_overlay(app):
    window = QWidget()
    window.resize(300, 80)
    layout = QHBoxLayout(window)
    center, undo, clear = (with_icon(QPushButton(text), name) for text, name in
                           (("Center", "select_target"), ("", "undo"), ("Clear", "warning")))
    undo.setFixedWidth(28)
    for button in (center, undo, clear):
        layout.addWidget(button)
    assert toolbar_buttons.compact_row(window, {undo: "Undo"}, keep=(clear,), descriptions={undo: "Undo the last change."}) == 2
    window.show()
    app.processEvents()
    assert center.text() == "" and icon_name(center) == "select_target" and center.accessibleName() == "Center"
    assert center.size() == undo.size() == QSize(toolbar_buttons.BUTTON_W, toolbar_buttons.BUTTON_H)
    assert clear.text() == "Clear"                        # kept in full
    assert "Undo the last change." in undo.toolTip()          # a description, not just the name
    QApplication.sendEvent(undo, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
    pill = window._toolbar_hover_pill
    assert pill.isVisible() and pill.text() == "Undo"
    assert undo.size().width() == toolbar_buttons.BUTTON_W    # the button itself never grows
    assert pill.geometry().right() <= window.width()          # never cropped by the window edge
    QApplication.sendEvent(undo, QEvent(QEvent.Type.Leave))
    assert not pill.isVisible()
    window.close()


def test_hover_name_slides_left_at_the_right_edge(app):
    window = QWidget()
    window.resize(160, 60)
    button = with_icon(QPushButton("More tools", window), "down")
    toolbar_buttons.compact(button)
    button.move(135, 10)
    window.show()
    app.processEvents()
    pill = toolbar_buttons._HoverExpand.show(button._hover_expand)
    assert pill.geometry().right() < window.width() and pill.x() < 135
    window.close()


def test_existing_tooltip_keeps_its_text(app):
    button = with_icon(QPushButton("Clean"), "clean")
    button.setToolTip("Auto-arrange overlapping nodes.")
    toolbar_buttons.compact(button)
    assert "Clean" in button.toolTip() and "Auto-arrange" in button.toolTip()


def test_every_described_toolbar_button_has_a_useful_tooltip():
    for name, description in toolbar_buttons.DESCRIPTIONS.values():
        assert len(description) > len(name) + 20
    assert "new board" in toolbar_buttons.DESCRIPTIONS["btn_add_workspace"][1].lower()


# -- jump to source ---------------------------------------------------------------
def test_chart_card_from_data_select_can_jump(app):
    view = BoardView()
    chart = _card(view, "chart", "entity.chart", caption="Fig 2",
                  data_dock={"provenance": {"source_path": "/p/a.pdf", "page_number": 3}})
    location = source_jump.source_location(chart)
    assert location["path"] == "/p/a.pdf" and location["page"] == 3
    assert source_jump.can_jump(chart)
    menu = QMenu()
    assert source_jump.add_menu_items(menu, view, chart) is not None
    assert any("Jump to Source" in a.text() for a in menu.actions())


def test_quote_card_uses_precise_jump(app):
    view = BoardView()
    quote = _card(view, "q", "entity.quote", exact_text="A passage", pdf_path="/p/a.pdf")
    source_jump.jump(view, quote)
    assert view.jumps == ["q"]


# -- find evidence ----------------------------------------------------------------
ITEM = {"artifact_id": "art-1", "artifact_type": "sentence", "source_id": "s1", "source_title": "A.pdf",
        "source_path": "/p/a.pdf", "locator": {"page": 2}, "page": 2, "timestamp": None,
        "text": "Scores rose six points after the data was enlarged.", "score": 1.0, "signals": [],
        "reason": "", "on_board": False}


def test_menu_only_on_claims_and_questions(app):
    view = BoardView()
    claim = _card(view, "c", "entity.claim", text="Bigger data helps")
    quote = _card(view, "q", "entity.quote", exact_text="x")
    for node, expected in ((claim, True), (quote, False)):
        menu = QMenu()
        evidence_finder.add_menu_items(menu, view, node)
        assert any("Find Evidence" in a.text() for a in menu.actions()) is expected


def test_add_places_a_linked_quote_beside_the_claim_once(app):
    view = BoardView()
    claim = _card(view, "c", "entity.claim", text="Bigger data helps")
    finder = evidence_finder.EvidenceFinder.for_view(view)
    finder._target = "c"
    node = finder.add(dict(ITEM), "relation.supports")
    assert node.node_id == "art-1" and node.entity_type == "entity.quote" and node.quote == ITEM["text"]
    assert node.pos().x() > claim.pos().x() + claim.rect().width()
    assert node.entity_properties["artifact_ref"]["artifact_id"] == "art-1"
    assert [(e.source_node, e.dest_node, e.relation_type) for e in view.edges] == [(node, claim, "relation.supports")]
    again = finder.add(dict(ITEM), "relation.supports")       # second press: same card, no duplicate edge
    assert again is node and len(view.edges) == 1 and len(view.nodes) == 2 and view.undo_points == 2


def test_dialog_lists_results_and_adds(app):
    view = BoardView()
    claim = _card(view, "c", "entity.claim", text="Bigger data helps")
    finder = evidence_finder.EvidenceFinder.for_view(view)
    finder._target = "c"
    dialog = EvidenceCandidatesDialog(view._ctx, finder, view)
    dialog.start(claim, "Bigger data helps")
    dialog.show_results({"items": [dict(ITEM)], "reranker": "lexical"})
    assert len(dialog.rows) == 1 and "AI Setup" in dialog.summary.text()
    labels = [b.text() for b in dialog.rows[0].findChildren(QPushButton)]
    assert labels == ["Jump to Source", "Supports", "Contradicts", "Add"]
    dialog.add(dialog.items[0], None)
    assert "art-1" in view.nodes and not view.edges
    dialog.show_results({"items": [], "reranker": "cross-encoder"})
    assert "No passages found" in dialog.summary.text()
    dialog.close()
