"""Suggested groups are reviewed before anything changes; workspace preferences; source picker entities."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView

from core.ontology.registry import OntologyRegistry
from core.registries import build_default_workspace_ai_tool_registry, build_default_workspace_node_type_registry
from core.services.knowledge.workspace_preferences import WorkspacePreferences, preferences
from gui.components.dialogs.workspace_ai_results_dialog import WorkspaceAIResultsDialog
from gui.components.dialogs.workspace_settings_tab import WorkspaceSettingsTab
from gui.workspace import source_picker, type_pickers
from gui.workspace.ai_tools import WorkspaceAITools
from gui.workspace.workspace_items import Node


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class FakeSettings:
    def __init__(self):
        self.data = {}

    def value(self, key, default=None):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value


class BoardView(QGraphicsView):
    def __init__(self, prefs=None):
        self.scene_obj = QGraphicsScene()
        super().__init__(self.scene_obj)
        self._ctx = type("Ctx", (), {"ontology_registry": OntologyRegistry(), "workspace_preferences": prefs,
                                     "workspace_ai_tools_registry": build_default_workspace_ai_tool_registry()})()
        self.workspace_node_types = build_default_workspace_node_type_registry()
        self.nodes, self.edges, self.undo_points = {}, [], 0
        self.connecting_node = None

    def save_state_for_undo(self):
        self.undo_points += 1

    def _refresh_graph_annotations(self):
        pass

    def _mark_workspace_dirty(self, autosave=False):
        pass

    def _emit_edge_added(self, *_):
        pass

    def _finish_connection_cleanup(self):
        self.connecting_node = None


def _card(view, node_id, text, x=0, y=0, entity_type="entity.claim"):
    registry = view._ctx.ontology_registry
    node = Node(node_id, "", text, "#334455", width=180, node_type_registry=view.workspace_node_types,
                ontology_registry=registry, entity_type=entity_type,
                entity_properties=registry.get_entity_blueprint(entity_type).build_default_properties({"text": text}))
    view.scene_obj.addItem(node)
    node.setPos(x, y)
    view.nodes[node_id] = node
    return node


def _groups_dialog(view):
    for i, x in enumerate((0, 250, 500, 750)):
        _card(view, f"c{i}", f"Card {i}", x, 300)
    tools = WorkspaceAITools(view)
    tool = view._ctx.workspace_ai_tools_registry.get("workspace.ai.group")
    payload = [{"label": "Compute access", "reason": "Both about chips.", "node_ids": ["c0", "c1"]},
               {"label": "Data quality", "reason": "Both about leaks.", "node_ids": ["c2", "c3"]}]
    return tools, WorkspaceAIResultsDialog(tools, tool, "groups", payload, {}, view)


def test_suggested_groups_change_nothing_until_approved(app):
    view = BoardView()
    tools, dialog = _groups_dialog(view)
    assert len(view.nodes) == 4 and not view.edges and view.undo_points == 0   # showing is read-only
    check, label, _ = dialog.group_rows[1]
    check.setChecked(False)                     # deny the second suggestion
    dialog.group_rows[0][1].setText("Chip supply")  # rename the first before applying
    assert dialog.apply() == 1
    assert view.undo_points == 1                 # one undo step for the whole apply
    added = [n for n in view.nodes.values() if n.node_id.startswith("group:")]
    assert len(added) == 1 and added[0].entity_state["ai_generated"] is True
    assert added[0].entity_state["is_verified"] is False
    assert "Chip supply" in (added[0].note or "")
    assert sorted(e.source_node.node_id for e in view.edges) == ["c0", "c1"]
    assert all(e.dest_node is added[0] and e.relation_state["ai_generated"] for e in view.edges)


def test_dismissing_suggestions_leaves_the_board_alone(app):
    view = BoardView()
    tools, dialog = _groups_dialog(view)
    dialog.close()
    assert len(view.nodes) == 4 and not view.edges and view.undo_points == 0
    assert tools.apply_groups([{"label": "x", "node_ids": ["c0", "missing"]}]) == 0   # needs two real cards


def test_results_dialog_says_it_is_generative(app):
    view = BoardView()
    tool = view._ctx.workspace_ai_tools_registry.get("workspace.ai.weakpoints")
    rows = [{"problem": "single_source", "label": "Only one source", "why": "One paper.", "next_step": "Find two.",
             "node_ids": []}]
    dialog = WorkspaceAIResultsDialog(WorkspaceAITools(view), tool, "issues", rows, {}, view)
    from PySide6.QtWidgets import QLabel
    texts = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "language model" in texts.lower() and "One paper." in texts
    assert "Only one source" in dialog.copy()


def test_preferences_coerce_clamp_and_reset():
    prefs = WorkspacePreferences(FakeSettings())
    assert prefs.get("open_connection_details") is True and prefs.get("ghost_threshold") == 75
    prefs.set("open_connection_details", "false")   # QSettings hands strings back on some platforms
    prefs.set("ghost_threshold", 300)
    prefs.set("find_evidence_results", "junk")
    assert prefs.get("open_connection_details") is False
    assert prefs.get("ghost_threshold") == 95 and prefs.get("find_evidence_results") == 12
    prefs.reset()
    assert prefs.get("open_connection_details") is True
    with pytest.raises(KeyError):
        prefs.set("unknown", 1)
    assert preferences(None) is None and preferences(object()) is None


def test_settings_tab_writes_preferences(app):
    prefs = WorkspacePreferences(FakeSettings())
    tab = WorkspaceSettingsTab(type("Ctx", (), {"workspace_preferences": prefs})())
    assert tab.connection_details.isChecked()
    tab.connection_details.setChecked(False)
    tab.ghost.setValue(80)
    assert prefs.get("open_connection_details") is False and prefs.get("ghost_threshold") == 80
    tab.reset()
    assert tab.connection_details.isChecked() and tab.ghost.value() == 75


@pytest.mark.parametrize("enabled,expected_calls", [(True, 1), (False, 0), (None, 0)])
def test_new_connection_opens_details_only_when_the_preference_is_on(app, monkeypatch, enabled, expected_calls):
    prefs = None
    if enabled is not None:
        prefs = WorkspacePreferences(FakeSettings())
        prefs.set("open_connection_details", enabled)
    view = BoardView(prefs)
    quote = _card(view, "q", "Score rose", entity_type="entity.quote")
    claim = _card(view, "c", "Scale helps", 300)
    calls = []
    import gui.workspace.connection_editor as editor
    monkeypatch.setattr(editor, "edit_connection", lambda *a, **k: calls.append(k) or True)
    monkeypatch.setattr(type_pickers, "pick_from_menu", lambda _view, rows: (rows[0][1], rows[0][2]))
    view.connecting_node = quote
    edge = type_pickers.finish_connection(view, claim)
    assert edge is not None and view.undo_points == 1
    assert len(calls) == expected_calls
    if calls:
        assert calls[0]["checkpoint"] is False    # creating + editing is one undo step


def test_source_picker_builds_a_source_card_from_a_project_source():
    source = {"id": "abc", "title": "Scaling Laws", "path": "/x/scaling.pdf", "source_type": "pdf",
              "metadata": {"authors": ["Kaplan", "McCandlish"], "year": 2020}}
    assert source_picker.display_name(source) == "Scaling Laws  ·  Kaplan, McCandlish — 2020  [pdf]"
    entity = source_picker.source_entity(source)
    assert entity["id"] == "source:abc" and entity["type"] == "entity.source"
    assert entity["source_id"] == entity["canonical_source_id"] == "abc" and entity["authors"] == "Kaplan, McCandlish"
    assert source_picker.project_sources(None) == []


def test_every_right_click_menu_builds_with_the_ai_submenu(app):
    """Regression: the node/edge/canvas/selection menus called a removed ``build_ai_menu``."""
    from unittest.mock import MagicMock
    from PySide6.QtWidgets import QMenu
    from gui.workspace import workspace_context_menus as menus
    from gui.workspace.workspace_items import Edge
    view = BoardView()
    view._ctx.workspace_ai_service = None
    a, b = _card(view, "a", "Scale helps"), _card(view, "b", "Score rose", 300, entity_type="entity.quote")
    edge = Edge(b, a, "supports", relation_type="relation.supports")
    host = MagicMock()
    for name in ("scene_obj", "nodes", "edges", "_ctx", "workspace_node_types"):
        setattr(host, name, getattr(view, name))
    host._llm.return_value = None             # "Local AI is not set up" branch
    built = [menus.build_canvas_context_menu(host, view), menus.build_edge_context_menu(host, view, edge),
             menus.build_selected_nodes_context_menu(host, view, [a, b]),
             menus.build_node_context_menu(host, view, a, [a], None)]
    for result in built:
        menu = result[0] if isinstance(result, tuple) else result
        titles = [action.text() for action in menu.actions()]
        assert "Generative AI tools (Beta)" in titles
    assert menus.build_ai_menu(host, QMenu()).title() == "Generative AI tools (Beta)"


def test_canvas_ignores_its_own_save_but_rebuilds_for_outside_changes(app, monkeypatch):
    """Regression: every save echoed back as a full scene rebuild, deleting items an open dialog still used
    ("Internal C++ object (EditableTextItem) already deleted" after connecting a chart to a question)."""
    from core.events.domains.workspace_events import WorkspaceEvent, WorkspaceEventPayload
    from core.services.workspace.workspace_service import WorkspaceService
    from gui.workspace import board_tools
    from gui.workspace.workspace_view import WorkspaceView
    sent = []
    bus = type("Bus", (), {"workspace_changed": type("S", (), {"emit": lambda self, *a: sent.append(a)})()})()
    service = WorkspaceService.__new__(WorkspaceService)
    service.pm, service.bus = type("PM", (), {"mark_dirty": lambda self, *_: None})(), bus
    service.mark_dirty(1, autosave=False)
    own = sent[-1][1]
    assert own.summary["from_view"] is True
    calls = []
    monkeypatch.setattr(board_tools, "schedule_resync", lambda view: calls.append(view))
    fake = type("V", (), {"current_workspace_id": 1})()
    WorkspaceView._handle_workspace_event(fake, WorkspaceEvent.CHANGED, own)
    assert calls == []
    WorkspaceView._handle_workspace_event(fake, WorkspaceEvent.CHANGED,
                                          WorkspaceEventPayload(workspace_id=1, summary={"relation_added": "r"}))
    assert calls == [fake]


def test_rebuild_waits_while_the_canvas_is_in_use_and_collapses_requests(app, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    from gui.workspace import board_tools
    view = BoardView()
    view.synced = 0
    view._sync_workspace = lambda: setattr(view, "synced", view.synced + 1)
    busy = {"on": True}
    monkeypatch.setattr(board_tools, "_busy", lambda _view: busy["on"])
    monkeypatch.setattr(board_tools, "RESYNC_RETRY_MS", 5)

    def spin(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    board_tools.schedule_resync(view)
    board_tools.schedule_resync(view)
    spin(30)
    assert view.synced == 0          # a dialog is open: nothing is deleted under it
    busy["on"] = False
    spin(30)
    assert view.synced == 1          # one rebuild once it closes
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QGraphicsTextItem
    assert board_tools._typing_in_card(view) is False
    editor = QGraphicsTextItem("typing")
    editor.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
    view.scene_obj.addItem(editor)
    view.scene_obj.setFocusItem(editor)
    assert board_tools._typing_in_card(view) is True


def test_editing_a_connection_that_was_removed_meanwhile_does_nothing(app, monkeypatch):
    from gui.workspace import connection_editor
    from gui.workspace.workspace_items import Edge
    view = BoardView()
    a, b = _card(view, "a", "Q?", entity_type="entity.question"), _card(view, "b", "chart", 300)
    edge = Edge(b, a, "answers", relation_type="relation.basic")
    view.scene_obj.addItem(edge)
    registry = view._ctx.ontology_registry

    class Dialog:
        swapped = False

        def __init__(self, *args):
            view.scene_obj.removeItem(edge)      # the board reloaded while the window was open

        def relation(self):
            return registry.get_relation_blueprint("relation.basic")

        def values(self):
            return {}

    monkeypatch.setattr(connection_editor, "ConnectionEditor", Dialog)
    monkeypatch.setattr(connection_editor, "exec_as_modal", lambda d: connection_editor.QDialog.DialogCode.Accepted)
    applied = []
    monkeypatch.setattr(connection_editor, "apply_editor_result", lambda *a, **k: applied.append(a))
    assert connection_editor.edit_connection(view, edge, registry, checkpoint=False) is False
    assert applied == []
