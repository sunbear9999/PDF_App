"""To-do add points in the GUI: live widgets in the detail pane, claim presets, term cards, selection shortcut."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QMenu, QPushButton, QWidget

from core.services.notifications import NotificationService
from core.services.todo import TodoService
from gui.components import todo_widgets
from gui.components.todo_add import install_todo_actions, register_selection_provider, selection_request
from gui.components.todo_requests import merge_request, passage_request, term_request
from gui.docks.todo.todo_dock import TodoWidget
from tests.services.intelligence.vector_fakes import Project


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


class Bus(QObject):
    todo_changed = Signal(object, object)
    source_switched = Signal(object, object)
    project_loaded = Signal(object, object)
    project_clearing_started = Signal(object, object)
    notification_requested = Signal(object)
    intelligence_action_requested = Signal(object, object)
    document_action_requested = Signal(object, object)


def _wait(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def dock(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    pm = Project()
    pm._conn.execute("PRAGMA foreign_keys = ON")
    bus = Bus()
    notes = NotificationService(bus, persist=False)
    notes.presenter_ready()
    ctx = SimpleNamespace(todo_service=TodoService(pm, bus), notification_service=notes, bus=bus)
    install_todo_actions(ctx)
    window = QMainWindow()
    widget = TodoWidget(ctx, window)
    window.setCentralWidget(widget)
    ctx.dock_manager = SimpleNamespace(spawn=lambda _id: SimpleNamespace(widget=lambda: widget))
    window.show()
    assert _wait(lambda: widget.list_id)
    yield SimpleNamespace(widget=widget, ctx=ctx, window=window, bus=bus, service=ctx.todo_service)
    widget.shutdown()
    window.close()


def _select(dock, item_id):
    dock.widget.reveal(dock.widget.list_id, item_id)
    return _wait(lambda: (dock.widget.detail.item or {}).get("item_id") == item_id)


def _host_widgets(detail):
    return [detail.widget_host.itemAt(i).widget() for i in range(detail.widget_host.count())]


def test_a_saved_search_card_works_inside_the_todo(dock, monkeypatch):
    opened = []
    monkeypatch.setattr("gui.components.external_search.open_external_search",
                        lambda ctx, engine, term: opened.append((engine, term)) or True)
    item = dock.service.add(term_request("ranked choice turnout", "Why it matters", "",
                                         [("🎓 Scholar", "scholar")]))
    assert _select(dock, item["item_id"])
    [card] = _host_widgets(dock.widget.detail)
    scholar = next(b for b in card.findChildren(QPushButton) if "Scholar" in b.text())
    scholar.click()
    assert opened == [("scholar", "ranked choice turnout")]
    assert _wait(lambda: (dock.service.get_item(item["item_id"])["suggestion"] or {}).get("reason") == "Searched scholar")
    assert _wait(lambda: dock.widget.detail.suggestion.isVisibleTo(dock.widget.detail))
    assert _host_widgets(dock.widget.detail) and _host_widgets(dock.widget.detail)[0] is not None


def test_merge_card_opens_the_decision_and_quote_shows_the_passage(dock):
    asked = []
    dock.bus.intelligence_action_requested.connect(lambda intent, payload: asked.append(payload))
    merge = dock.service.add(merge_request({"artifact_id": "e1", "exact_text": "RCV"},
                                           {"artifact_id": "e2", "exact_text": "Ranked choice voting"}))
    assert _select(dock, merge["item_id"])
    [card] = _host_widgets(dock.widget.detail)
    next(b for b in card.findChildren(QPushButton) if "Keep separate" in b.text()).click()
    assert asked and (asked[0].artifact_id, asked[0].command, asked[0].values) == (
        "e1", "entity_never_merge", {"target_id": "e2"})
    passage = dock.service.add(passage_request("Turnout rose by four points.", path="/a.pdf", page=2))
    assert _select(dock, passage["item_id"])
    [quote] = _host_widgets(dock.widget.detail)
    assert any("Turnout rose" in label.text() for label in quote.findChildren(QLabel))
    assert dock.widget.detail.jump.isVisibleTo(dock.widget.detail)      # path → open the file at the page


def test_unknown_widget_types_fall_back_to_text(app):
    parent = QWidget()
    widget = todo_widgets.build_widget(None, {"widget": {"type": "plugin.chart", "values": [1, 2]}}, parent)
    assert any("values" in label.text() for label in widget.findChildren(QLabel))
    todo_widgets.register_widget("plugin.broken", lambda ctx, item, parent: 1 / 0)
    try:
        broken = todo_widgets.build_widget(None, {"widget": {"type": "plugin.broken", "x": 1}}, parent)
        assert any("could not be shown" in label.text() for label in broken.findChildren(QLabel))
    finally:
        todo_widgets.unregister_widget("plugin.broken")
    assert todo_widgets.build_widget(None, {"widget": {}}, parent) is None


def test_workspace_claim_presets_add_steps(dock):
    from gui.workspace.workspace_context_menus import _add_claim_todo_menu
    menu = QMenu(dock.window)
    view = SimpleNamespace(_ctx=dock.ctx)
    node = SimpleNamespace(node_id="n1", note="Reform raises turnout", quote="", pdf_path="", page_num=None,
                           source_id="", entity_type="note")
    _add_claim_todo_menu(menu, view, node)
    [sub] = menu.findChildren(QMenu)
    labels = [a.text() for a in sub.actions() if a.text()]
    assert "Find disagreeing sources" in labels and labels[-1] == "Choose group and note…"
    next(a for a in sub.actions() if a.text() == "Find disagreeing sources").trigger()
    assert _wait(lambda: len(dock.service.tree()["items"]) == 3)
    tree = dock.service.tree()
    claim = next(i for i in tree["items"] if not i["parent_id"])
    assert claim["kind"] == "claim" and claim["title"].startswith("Find disagreeing sources")
    assert [g["title"] for g in tree["groups"]] == ["Evidence to find"]


def test_term_card_has_a_todo_button(app):
    from gui.docks.unified_research.components.universal_search_components import ReusableTermCard
    card = ReusableTermCard("ranked choice", "why", [("🎓 Scholar", "scholar")], {}, angle="history")
    sent = []
    card.action_requested.connect(lambda action, data: sent.append((action, data)))
    card.btn_todo.click()
    assert sent == [("add_todo", {"term": "ranked choice", "description": "why", "angle": "history",
                                  "interactive": False})]
    assert ReusableTermCard("x", "", [], {}, todo_button=False).btn_todo is None


def test_selection_shortcut_asks_the_nearest_provider(app):
    outer = QWidget()
    inner = QWidget(outer)
    leaf = QWidget(inner)
    register_selection_provider(outer, lambda: {"title": "outer"})
    register_selection_provider(inner, lambda: None)            # nothing selected here: keep walking up
    assert selection_request(leaf) == {"title": "outer"}
    assert selection_request(None) is None


def test_external_search_urls():
    from gui.components.external_search import external_search_url
    assert external_search_url("scholar", "a b") == "https://scholar.google.com/scholar?q=a+b"
    assert external_search_url("custom", "x", "https://e.org/?q={term}") == "https://e.org/?q=x"
    assert external_search_url("nope", "x") == "" and external_search_url("jstor", "") == ""
