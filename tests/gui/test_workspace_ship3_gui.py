"""Ship 3 canvas: duplicate guard, Expand mentions previews, image cards, entity picker, Send to Workspace."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QGraphicsScene

from core.models.workspace_models import EdgeModel, NodeModel, WorkspaceModel
from core.ontology.registry import OntologyRegistry
from core.registries import build_default_workspace_node_type_registry
from core.services.knowledge.graph_analysis_service import GraphAnalysisService
from gui.workspace import board_sources, card_blocks, graph_import_guard
from gui.workspace.mention_expansion import (ACTION_DISMISS, ACTION_KEEP, KIND_HEADER, KIND_MORE, KIND_QUOTE,
                                             MentionExpansion, card_actions, is_preview, preview_kind, previews_of)
from gui.workspace.workspace_items import Edge, Node


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class FakeBus:
    def __init__(self):
        self.emitted = []
        self.workspace_action_requested = type("Signal", (), {"emit": lambda _s, *a: self.emitted.append(a)})()
        self.source_action_requested = type("Signal", (), {"emit": lambda _s, *a: self.emitted.append(a)})()


class FakePM:
    project_filepath = "/tmp/p.papyrus"

    def __init__(self):
        self.records = {}

    def get_source_record_by_path(self, path):
        return self.records.get(path)

    def list_sources(self):
        return list(self.records.values())


class FakeView:
    def __init__(self):
        self._ctx = type("Ctx", (), {"ontology_registry": OntologyRegistry(), "bus": FakeBus(), "project_manager": FakePM()})()
        self.scene_obj = QGraphicsScene()
        self.nodes, self.edges = {}, []
        self.workspace_node_types = build_default_workspace_node_type_registry()
        self.workspace_actions = None
        self.undo_points = 0
        self._similarity_signature = None

    def save_state_for_undo(self):
        self.undo_points += 1

    def _refresh_graph_annotations(self):
        pass

    def _mark_workspace_dirty(self, autosave=False):
        pass

    def _emit_node_updated(self, *_):
        pass

    def delete_edge(self, edge):
        if edge in self.edges:
            self.edges.remove(edge)
        for node in (edge.source_node, edge.dest_node):
            if edge in node.edges:
                node.edges.remove(edge)
        self.scene_obj.removeItem(edge)

    def delete_node(self, node, delete_highlight=False):
        for edge in list(node.edges):
            self.delete_edge(edge)
        self.scene_obj.removeItem(node)
        self.nodes.pop(node.node_id, None)

    def mapToScene(self, *_):
        return QPointF(0, 0)

    def viewport(self):
        return type("V", (), {"rect": lambda _s: type("R", (), {"center": lambda _r: QPointF(0, 0)})()})()


def _entity(view, node_id="ada", entity_type="entity.person_org", x=0, y=0, **props):
    registry = view._ctx.ontology_registry
    node = Node(node_id, "", "Ada Lovelace", "#334455", width=180, node_type_registry=view.workspace_node_types,
                ontology_registry=registry, entity_type=entity_type,
                entity_properties=registry.get_entity_blueprint(entity_type).build_default_properties(props))
    view.scene_obj.addItem(node)
    node.setPos(x, y)
    view.nodes[node_id] = node
    return node


def _quotes(count, sources=("s1", "s2")):
    return [{"id": f"preview:m{i}", "type": "entity.quote", "text": f"Sentence {i}", "exact_text": f"Sentence {i}",
             "source_id": sources[i % len(sources)], "source_title": f"{sources[i % len(sources)]}.pdf",
             "pdf_path": f"/tmp/{sources[i % len(sources)]}.pdf", "page_num": i, "artifact_ref": {"artifact_id": f"m{i}"}}
            for i in range(count)]


def _rect(node):
    return node.sceneBoundingRect()


def test_duplicate_guard_reuses_cards_by_artifact(app):
    view = FakeView()
    _entity(view, "card-1", artifact_ref={"artifact_id": "ada"})
    entities, relations, existing = graph_import_guard.reuse_existing(
        view, [{"id": "ada", "artifact_ref": {"artifact_id": "ada"}}, {"id": "new"}],
        [{"id": "r", "source": "new", "target": "ada"}])
    assert existing == ["card-1"] and entities[0]["id"] == "card-1" and entities[1]["id"] == "new"
    assert relations[0]["target"] == "card-1"


def test_expand_mentions_places_a_column_with_headers_and_more(app):
    view = FakeView()
    entity = _entity(view)
    blocker = _entity(view, "blocker", "entity.claim", x=entity.rect().width() + 90, y=150)
    created = MentionExpansion(view).place(entity, _quotes(10), has_more=True, cursor="c1")
    kinds = [preview_kind(n) for n in created]
    assert kinds.count(KIND_QUOTE) == 10 and kinds.count(KIND_HEADER) == 2 and kinds[-1] == KIND_MORE
    assert view.undo_points == 1
    column_x = {round(n.pos().x()) for n in created}
    assert len(column_x) == 1 and column_x.pop() > entity.pos().x() + entity.rect().width()
    rects = [_rect(n) for n in created] + [_rect(blocker)]
    assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    edges = [e for e in view.edges if e.dest_node is entity]
    assert len(edges) == 10 and {e.relation_type for e in edges} == {"relation.references"}
    assert entity.entity_state["mention_expansion"] == {"cursor": "c1", "shown": 10, "done": False}
    assert [text for text, _a, _r in card_actions(entity)] == ["Keep all", "Dismiss remaining"]


def test_show_more_appends_below_and_replaces_the_more_card(app):
    view = FakeView()
    entity = _entity(view)
    expansion = MentionExpansion(view)
    first = expansion.place(entity, _quotes(10)[:5], has_more=True, cursor="c1")
    lowest = max(n.pos().y() + n.rect().height() for n in first if preview_kind(n) != KIND_MORE)
    second = expansion.place(entity, _quotes(10)[5:], has_more=False, cursor="")
    assert [n for n in previews_of(view, entity.node_id) if preview_kind(n) == KIND_MORE] == []
    assert min(n.pos().y() for n in second) >= lowest
    assert sum(1 for n in second if preview_kind(n) == KIND_HEADER) == 0  # both documents already have headers
    assert entity.entity_state["mention_expansion"]["done"] is True


def test_keep_and_dismiss_previews_and_headers(app):
    view = FakeView()
    entity = _entity(view)
    expansion = MentionExpansion(view)
    created = expansion.place(entity, _quotes(2), has_more=False, cursor="")
    kept, dropped = [n for n in created if preview_kind(n) == KIND_QUOTE]
    rows = card_blocks.collect(kept, view._ctx.ontology_registry.get_entity_blueprint("entity.quote"))
    assert [r["action"] for r in rows if r.get("action")] == [ACTION_KEEP, ACTION_DISMISS]
    expansion.handle_action(kept, ACTION_KEEP)
    assert not is_preview(kept) and kept.node_id in view.nodes
    assert not any((e.relation_state or {}).get("preview") for e in kept.edges)
    expansion.handle_action(dropped, ACTION_DISMISS)
    assert dropped.node_id not in view.nodes
    headers = [n for n in previews_of(view, entity.node_id) if preview_kind(n) == KIND_HEADER]
    assert len(headers) == 1  # the dismissed quote's document header went with it
    assert expansion.dismiss_all(entity) == 1 and previews_of(view, entity.node_id) == []
    assert view.undo_points == 4


def test_previews_stay_out_of_rollups_until_kept():
    def node(node_id, entity_type, preview=False):
        return NodeModel(id=node_id, quote="", note=node_id, color="#000", is_custom=True, x=0, y=0, width=1, height=1,
                         entity_type=entity_type, entity_state={"preview": True} if preview else {})
    claim, quote = node("c", "entity.claim"), node("q", "entity.quote", preview=True)
    edge = EdgeModel(id="e", source="q", target="c", label="", color="#888", weight=2, relation_type="relation.supports")
    facts = GraphAnalysisService().analyze_workspace(WorkspaceModel(workspace_id=1, nodes=[claim, quote], edges=[edge]))
    assert not facts["c"].metrics.get("supporting_evidence_count")
    quote.entity_state = {}
    facts = GraphAnalysisService().analyze_workspace(WorkspaceModel(workspace_id=1, nodes=[claim, quote], edges=[edge]))
    assert facts["c"].metrics.get("supporting_evidence_count") == 1


def test_image_becomes_a_chart_card_with_thumbnail_and_converts_to_benchmark(app, tmp_path):
    view = FakeView()
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("#268bd2"))
    path = str(tmp_path / "mmlu_scores.png")
    image.save(path)
    view._ctx.project_manager.records[path] = {"id": "src-img", "path": path, "title": "mmlu_scores.png"}
    node = board_sources.add_image_card(view, path, QPointF(10, 10))
    props = node.entity_properties
    assert node.entity_type == "entity.chart" and props["image_ref"] == path and props["media_type"] == "png"
    assert props["source_id"] == "src-img" and props["caption"] == "mmlu scores" and view.undo_points == 1
    node.refresh_layout()
    assert any(row["type"] == "image" for row in node._card_detail_placed)
    assert board_sources.convert_to_benchmark(view, node)
    assert node.entity_type == "entity.benchmark" and node.entity_properties["metric"] == "mmlu scores"
    assert node.entity_properties["image_ref"] == path


def test_image_not_yet_a_source_goes_through_add_files(app, tmp_path):
    view = FakeView()
    path = str(tmp_path / "chart.jpg")
    image = QImage(10, 10, QImage.Format.Format_RGB32)
    image.save(path)
    board_sources.ensure_source(view._ctx, path)
    intent, payload = view._ctx.bus.emitted[-1]
    assert intent.name == "ADD_FILES" and payload.paths == [path]
    assert board_sources.dropped_image_paths(None) == [] and board_sources.is_image("x.PNG")


def test_entity_picker_keeps_ticks_across_pages_and_sends(app, monkeypatch):
    from gui.components.dialogs.workspace_entity_picker import WorkspaceEntityPicker
    ctx = type("Ctx", (), {"bus": None, "project_manager": None, "artifact_service": None})()
    dialog = WorkspaceEntityPicker(ctx)
    calls = []
    monkeypatch.setattr(dialog.runner, "start", lambda op, **kw: calls.append((op, kw)) or True)
    rows = [{"artifact_id": f"e{i}", "exact_text": f"Name {i}", "metadata": {"entity_type": "PERSON", "mention_count": i},
             "ontology_type": "entity.person_org"} for i in range(3)]
    dialog.show_page({"items": rows, "next_cursor": "c2", "facets": {"PERSON": 3, "LAW": 1}})
    assert dialog.type_combo.count() == 3 and dialog.more_button.isEnabled()
    dialog.list.item(0).setCheckState(Qt.CheckState.Checked)
    dialog.show_page({"items": [{"artifact_id": "e9", "exact_text": "Other", "metadata": {}, "ontology_type": "entity.concept"}],
                      "next_cursor": ""}, append=True)
    dialog.list.item(3).setCheckState(Qt.CheckState.Checked)
    dialog.show_page({"items": rows, "next_cursor": ""})   # a new search shows e0 again: still ticked
    assert dialog.list.item(0).checkState() == Qt.CheckState.Checked and set(dialog.chosen) == {"e0", "e9"}
    assert "Person/Org" in dialog.list.item(0).text()
    dialog.evidence.setChecked(True)
    dialog.add()
    operation, arguments = calls[-1]
    assert operation == "send_graph" and arguments["with_evidence"] is True
    assert {row["artifact_id"] for row in arguments["rows"]} == {"e0", "e9"}
    dialog.runner.shutdown()
    dialog.deleteLater()


def test_send_to_workspace_filters_rows_and_emits_import_graph(app, monkeypatch):
    from gui.components import send_to_workspace
    bus = FakeBus()
    ctx = type("Ctx", (), {"bus": bus, "project_manager": None, "artifact_service": None})()
    rows = [{"artifact_id": "a", "artifact_type": "entity"}, {"artifact_id": "r", "artifact_type": "run"}]
    sender = send_to_workspace.SendToWorkspace(ctx, None, lambda: rows)
    calls = []
    monkeypatch.setattr(sender.runner, "start", lambda op, **kw: calls.append((op, kw)) or True)
    assert sender.send(with_evidence=True)
    assert calls[-1][0] == "send_graph" and [r["artifact_id"] for r in calls[-1][1]["rows"]] == ["a"]
    sender.runner.result = {"entities": [{"id": "a"}], "relations": []}
    sender._done("send_graph")
    intent, payload = bus.emitted[-1]
    assert intent.name == "IMPORT_GRAPH" and payload.extra["registered_types"] and payload.extra["focus_existing"]
    sender.runner.shutdown()
