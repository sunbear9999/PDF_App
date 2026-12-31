"""Ship 2 canvas: card detail band, zoom level of detail, edge styling, the connection editor,
suggested-link Keep/Dismiss, Smart connect and presets on Change type."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QGraphicsScene, QPlainTextEdit

from core.ontology import rollup_contract as C
from core.ontology.registry import OntologyRegistry
from core.registries import build_default_workspace_node_type_registry
from gui.workspace import card_blocks, connection_editor, edge_style, node_type_change, type_pickers
from gui.workspace.workspace_items import Edge, Node


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class FakeView:
    def __init__(self):
        self._ctx = type("Ctx", (), {"ontology_registry": OntologyRegistry()})()
        self.scene_obj = QGraphicsScene()
        self.nodes, self.edges = {}, []
        self.workspace_node_types = build_default_workspace_node_type_registry()
        self.undo_points, self.updates, self.added = 0, [], []
        self.connecting_node = None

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
        self.added.append(model)

    def _finish_connection_cleanup(self):
        self.connecting_node = None

    def _choose_entity_blueprint(self, **_kwargs):
        return self.choice

    def delete_edge(self, edge):
        self.edges.remove(edge)
        self.scene_obj.removeItem(edge)

    def add(self, node):
        self.scene_obj.addItem(node)
        self.nodes[node.node_id] = node
        return node

    def connect(self, source, target, relation_type, label="", **props):
        registry = self._ctx.ontology_registry
        defaults = registry.get_relation_blueprint(relation_type).build_default_properties(props)
        edge = Edge(source, target, label, relation_type=relation_type, relation_properties=defaults)
        self.scene_obj.addItem(edge)
        self.edges.append(edge)
        return edge


def _node(view, node_id, entity_type, note="", metrics=None, **props):
    registry = view._ctx.ontology_registry
    properties = registry.get_entity_blueprint(entity_type).build_default_properties(props)
    if metrics:
        properties["computed_metrics"] = metrics
    return view.add(Node(node_id, "", note, "#334455", width=180, node_type_registry=view.workspace_node_types,
                         ontology_registry=registry, entity_type=entity_type, entity_properties=properties))


CLAIM_METRICS = {C.METRIC_FOR: 3, C.METRIC_AGAINST: 1, C.METRIC_CRITIQUE: 0, C.METRIC_SOURCES: 2,
                 C.METRIC_CONFIDENCE: 0.82, C.METRIC_SUGGESTED_STATUS: "supported"}


def test_claim_card_shows_word_confidence_balance_and_role_without_question_marks(app):
    view = FakeView()
    claim = _node(view, "c", "entity.claim", "Models overfit", CLAIM_METRICS,
                  argument_role="counterargument", epistemic_status="supported")
    claim.refresh_layout()
    texts = [badge["text"] for badge in claim.metric_badges]
    assert texts and not any("?" in text for text in texts)
    conf = next(b for b in claim.metric_badges if b["key"] == C.METRIC_CONFIDENCE)
    assert conf["text"] == "Strong" and conf["bar"] == pytest.approx(0.82)
    assert not any(text.startswith("Critiques") for text in texts)  # zero critiques: hidden
    kinds = {row["type"]: row for row in claim._card_detail_placed}
    assert "balance_bar" in kinds and [count for count, _ in kinds["balance_bar"]["parts"]] == [3, 1, 0]
    chips = [row["text"] for row in claim._card_detail_placed if row["type"] == "chip"]
    assert "Counterargument" in chips
    assert not any(text.startswith("Suggested") for text in chips)  # same as the user's status: hidden


def test_suggested_status_chip_only_when_it_differs(app):
    view = FakeView()
    claim = _node(view, "c", "entity.claim", "x", {**CLAIM_METRICS, C.METRIC_SUGGESTED_STATUS: "contested"},
                  epistemic_status="draft")
    claim.refresh_layout()
    assert "Suggested: Contested" in [row.get("text") for row in claim._card_detail_placed]


def test_zoomed_out_cards_simplify_and_hover_restores(app):
    view = FakeView()
    claim = _node(view, "c", "entity.claim", "x", CLAIM_METRICS, argument_role="warrant")
    claim.card_lod = card_blocks.LOD_COMPACT
    claim.refresh_layout()
    assert claim.metric_badges == [] and [r["type"] for r in claim._card_detail_placed] == ["balance_bar"]
    claim.card_lod = card_blocks.LOD_MINIMAL
    claim.refresh_layout()
    assert claim._card_detail_placed == [] and not claim.text_item.isVisible()
    claim.is_hovered = True
    claim.refresh_layout()
    assert claim.metric_badges and claim.text_item.isVisible()
    assert card_blocks.lod_for_zoom(0.3) == card_blocks.LOD_MINIMAL
    assert card_blocks.lod_for_zoom(0.5) == card_blocks.LOD_COMPACT
    assert card_blocks.lod_for_zoom(1.0) == card_blocks.LOD_FULL


def test_benchmark_headline_and_section_outline_rows(app):
    view = FakeView()
    bench = _node(view, "b", "entity.benchmark", "", None, metric="MMLU", value="87.2", baseline="81", units="%")
    bench.refresh_layout()
    headline = next(r for r in bench._card_detail_placed if r["type"] == "headline")
    assert headline["text"] == "87.2 % vs 81 (+6.2)" and headline["role"] == "badge_for"
    outline = [{"label": f"Point {i}"} for i in range(6)]
    section = _node(view, "s", "entity.section", "", {C.METRIC_OUTLINE: outline, C.METRIC_ANSWER_CLAIMS: 6}, title="Intro")
    section.refresh_layout()
    row = next(r for r in section._card_detail_placed if r["type"] == "outline")
    assert row["lines"][0] == "1. Point 0" and row["lines"][-1] == "… 2 more"


def test_edge_width_dash_label_and_tooltip(app):
    view = FakeView()
    quote = _node(view, "q", "entity.quote", "Sea level rose", exact_text="Sea level rose")
    claim = _node(view, "c", "entity.claim", "Warming is real")
    strong = view.connect(quote, claim, "relation.supports", "Supports", strength=1.0, description="Direct measurement")
    weak = view.connect(quote, claim, "relation.supports", "Supports", strength=0.1)
    assert strong.pen().widthF() > weak.pen().widthF()
    tip = strong.toolTip()
    assert "supports" in tip and "Direct measurement" in tip and "Strength: strong" in tip
    edge_style.apply(strong, zoom=0.5)
    assert not strong.text_item.isVisible() and strong._glyph_item.isVisible()
    edge_style.apply(strong, zoom=1.0)
    assert strong.text_item.isVisible() and not strong._glyph_item.isVisible()
    similar = view.connect(quote, claim, "relation.similar_to", "Similar To")
    assert similar.pen().style() == Qt.PenStyle.DashLine and similar.pen().color().alpha() < 255
    assert "Suggested link" in similar.toolTip()


def test_keep_and_dismiss_suggested_links(app):
    view = FakeView()
    a, b = _node(view, "a", "entity.claim", "A"), _node(view, "b", "entity.claim", "B")
    kept = view.connect(a, b, "relation.similar_to", "Similar To")
    connection_editor.keep_suggestion(view, kept)
    assert kept.relation_state["kept"] and not edge_style.is_suggestion(kept)
    assert kept.pen().color().alpha() == 255
    dropped = view.connect(a, b, "relation.similar_to", "Similar To")
    connection_editor.dismiss_suggestion(view, dropped)
    assert dropped not in view.edges and view.undo_points == 2


def test_editor_groups_types_and_keeps_label_and_custom_keys(app):
    view = FakeView()
    registry = view._ctx.ontology_registry
    quote = _node(view, "q", "entity.quote", "Q", exact_text="Q")
    claim = _node(view, "c", "entity.claim", "C")
    edge = view.connect(quote, claim, "relation.supports", "my label", strength=0.5, view_ids=["v1"])
    edge.relation_properties["custom_key"] = 7
    dialog = connection_editor.ConnectionEditor(None, edge, registry)
    headers = [dialog.type_combo.itemText(i) for i in range(dialog.type_combo.count()) if dialog.type_combo.itemData(i) is None]
    assert headers and all(text.startswith("—") for text in headers)
    assert "Refutes" not in [dialog.type_combo.itemText(i) for i in range(dialog.type_combo.count())]
    assert "supports" in dialog.sentence_label.text()
    description = next(c for c in dialog.controls if c.field.key == "description")
    assert isinstance(description.widget, QPlainTextEdit)
    description.widget.setPlainText("Because the quote measures it")
    connection_editor.apply_editor_result(view, edge, registry, dialog.relation(), dialog.values(), dialog.swapped)
    props = edge.relation_properties
    assert props["description"] == "Because the quote measures it" and props["custom_key"] == 7
    assert props["view_ids"] == ["v1"] and props["strength"] == 0.5 and edge.label_text == "my label"
    assert view.undo_points == 1
    dialog.deleteLater()


def test_swap_direction_keeps_edge_id(app):
    view = FakeView()
    registry = view._ctx.ontology_registry
    a, b = _node(view, "a", "entity.claim", "A"), _node(view, "b", "entity.claim", "B")
    edge = view.connect(a, b, "relation.contradicts", "Contradicts")
    edge_id = edge.edge_id
    dialog = connection_editor.ConnectionEditor(None, edge, registry)
    dialog.swap_button.click()
    assert dialog.sentence_label.text().startswith("‘B’")
    connection_editor.apply_editor_result(view, edge, registry, dialog.relation(), dialog.values(), dialog.swapped)
    assert edge.edge_id == edge_id and edge.source_node is b and edge.dest_node is a
    assert view.undo_points == 1
    dialog.deleteLater()


def test_follow_up_direction_is_stored_canonically(app):
    view = FakeView()
    registry = view._ctx.ontology_registry
    parent = _node(view, "p", "entity.question", "Parent?")
    child = _node(view, "k", "entity.question", "Child?")
    edge = view.connect(parent, child, "relation.follow_up", "Follow-up")
    dialog = connection_editor.ConnectionEditor(None, edge, registry)
    direction = next(c for c in dialog.controls if c.field.key == "relation_direction")
    direction.widget.setCurrentIndex(direction.widget.findData(C.DIRECTION_TARGET_FOLLOWS))
    assert direction.widget.currentText() == "‘Child?’ is a follow-up to ‘Parent?’"
    blocking = next(c for c in dialog.controls if c.field.key == "blocks_parent_completion")
    assert isinstance(blocking.widget, QCheckBox)
    blocking.widget.setChecked(True)
    connection_editor.apply_editor_result(view, edge, registry, dialog.relation(), dialog.values(), dialog.swapped)
    props = edge.relation_properties
    assert edge.source_node is child and edge.dest_node is parent
    assert props["relation_direction"] == C.DIRECTION_SOURCE_FOLLOWS and props["orientation_canonicalized"] is True
    assert props["blocks_parent_completion"] is True
    dialog.deleteLater()


def test_smart_connect_offers_ranked_types_and_creates_the_pick(app, monkeypatch):
    view = FakeView()
    quote = _node(view, "q", "entity.quote", "Q", exact_text="Q")
    claim = _node(view, "c", "entity.claim", "C")
    seen = {}

    def pick(_view, rows):
        seen["rows"] = [blueprint.type_key for _text, blueprint, _rev in rows]
        return rows[0][1], rows[0][2]
    monkeypatch.setattr(type_pickers, "pick_from_menu", pick)
    view.connecting_node = quote
    edge = type_pickers.finish_connection(view, claim)
    assert seen["rows"][:3] == ["relation.supports", "relation.contradicts", "relation.critiques"]
    assert seen["rows"][-1] == "relation.basic"
    assert edge.relation_type == "relation.supports" and view.undo_points == 1 and view.connecting_node is None


def test_counterargument_preset_on_an_existing_claim_is_one_undo(app):
    view = FakeView()
    registry = view._ctx.ontology_registry
    claim = _node(view, "c", "entity.claim", "AI is fair")
    choices = dict((label, choice) for label, choice in type_pickers.entity_choices(registry))
    view.choice = next(choice for label, choice in choices.items() if "Counterargument" in label)
    node_type_change.change_node_type(view, claim)
    assert claim.entity_properties["argument_role"] == "counterargument"
    assert claim.color == view.choice.preset_color and view.undo_points == 1


def test_every_edge_menu_action_exists_on_edge():
    """The right-click menu calls these; a missing one fails silently inside Qt."""
    import inspect
    import re
    from gui.workspace import workspace_view
    source = inspect.getsource(workspace_view.WorkspaceView.contextMenuEvent)
    edge_block = source[source.index("isinstance(item, Edge)"):]
    edge_block = edge_block[:edge_block.index("if item is None")]
    called = set(re.findall(r"item\.(trigger_\w+)\(", edge_block))
    assert {"trigger_type_change", "trigger_attributes_change"} <= called
    assert all(hasattr(Edge, name) for name in called), called - {n for n in called if hasattr(Edge, n)}


def test_edit_connection_menu_reaches_the_editor(app, monkeypatch):
    from core.events.domains.workspace_events import WorkspaceIntent
    from gui.workspace import workspace_view
    view = FakeView()
    a, b = _node(view, "a", "entity.claim", "A"), _node(view, "b", "entity.claim", "B")
    edge = view.connect(a, b, "relation.supports", "Supports")
    emitted, opened = [], []
    edge.bus = type("Bus", (), {"workspace_action_requested": type("Sig", (), {
        "emit": staticmethod(lambda intent, payload: emitted.append((intent, payload)))})()})()
    edge.trigger_type_change()
    edge.trigger_attributes_change()
    assert [intent for intent, _ in emitted] == [WorkspaceIntent.EDGE_TYPE_REQUEST, WorkspaceIntent.EDGE_ATTRIBUTES_REQUEST]
    monkeypatch.setattr(connection_editor, "edit_connection", lambda v, e, r, t=None: opened.append(e) or True)
    view._theme = lambda: None
    for intent, payload in emitted:
        view._change_edge_type = lambda e: workspace_view.WorkspaceView._change_edge_type(view, e)
        view._edit_edge_attributes = lambda e: workspace_view.WorkspaceView._edit_edge_attributes(view, e)
        workspace_view.WorkspaceView.handle_incoming_intent(view, intent, payload)
    assert opened == [edge, edge]


@pytest.mark.parametrize("sources,supporting,text", [
    (1, 1, "1 source · not corroborated"), (2, 1, "1 supporting source · not corroborated"),
    (3, 2, "2 sources support"), (1, 0, None)])
def test_corroboration_chip_is_separate_from_strength(app, sources, supporting, text):
    rows = {"p": {"label": "Paper <A>", "for": 4, "against": 0, "critique": 3}}
    view = FakeView()
    claim = _node(view, "c", "entity.claim", "Trees cool", {
        **CLAIM_METRICS, C.METRIC_SOURCES: sources, C.METRIC_SUPPORTING_SOURCES: supporting,
        C.METRIC_BREAKDOWN: {"sources": rows, "unlinked": {}}})
    claim.refresh_layout()
    chips = [row for row in claim._card_detail_placed if "corroborated" in row.get("text", "") or "sources support" in row.get("text", "")]
    assert [row["text"] for row in chips] == ([text] if text else [])
    assert any(badge["text"] == "Strong" for badge in claim.metric_badges)
    if chips:
        assert "Paper &lt;A&gt;" in chips[0]["tip"] and "not independent" in chips[0]["tip"]
