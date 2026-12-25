"""Reading list tab: build, cards, Jump, Info, Add to To-do, save and reopen — no stray windows."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from core.services.notifications import NotificationService
from core.services.todo import TodoService
from gui.components.reading_list.cards import RangeCard, SourceCard
from gui.components.reading_list.panel import ReadingListPanel, source_todo_request
from tests.services.intelligence.test_reading_list_service import _project


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


@pytest.fixture
def toplevel_watch(monkeypatch):
    shown = []
    original = QWidget.setVisible

    def patched(self, visible):
        if visible and self.isWindow() and self.parent() is None and not isinstance(self, QMainWindow):
            shown.append(type(self).__name__)
        return original(self, visible)

    monkeypatch.setattr(QWidget, "setVisible", patched)
    return shown


class Bus(QObject):
    gui_action_requested = Signal(object, object)
    project_clearing_started = Signal(object, object)
    todo_changed = Signal(object, object)
    notification_requested = Signal(object)


def _wait(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


def _panel():
    pm, llm, service, focus = _project()
    bus = Bus()
    pm.db_lock = getattr(pm, "db_lock", None) or __import__("threading").RLock()
    notes = NotificationService(bus, persist=False)
    notes.presenter_ready()
    ctx = SimpleNamespace(reading_list_service=service, research_focus_service=focus, bus=bus, llm_manager=llm,
                          todo_service=TodoService(pm, bus), notification_service=notes)
    window = QMainWindow()
    opened = []
    panel = ReadingListPanel(ctx, None, window)
    window.setCentralWidget(panel)
    jumps = []
    panel.navigator.navigate = jumps.append
    window.show()
    return panel, window, ctx, jumps, opened


def _build(panel):
    panel.boxes.set_terms([{"text": "RCV"}, {"text": "voter turnout", "scope": "general", "threshold": 0.7}])
    panel.filters.set_values({"threshold": 0.65, "max_span": 3})
    panel.run()
    assert _wait(lambda: panel.result)


def _cards(panel, key, kind):
    _body, layout, _title = panel.sections[key]
    return [layout.itemAt(i).widget() for i in range(layout.count()) if isinstance(layout.itemAt(i).widget(), kind)]


def test_build_shows_ranges_and_sources_and_jump_info_work(app, toplevel_watch):
    panel, window, _ctx, jumps, _opened = _panel()
    _build(panel)
    ranges = _cards(panel, "ranges", RangeCard)
    assert ranges and "p. 38 (PDF 46)" in ranges[0].findChildren(type(panel.status))[0].text()
    assert panel.results.tabText(0).startswith("Reading ranges (")
    ranges[0].info_button.click()
    assert ranges[0].info.isVisibleTo(ranges[0]) and "Strength" in ranges[0].info.text()
    ranges[0].jump.click()
    assert jumps == [panel.result["ranges"][0]["jump_artifact_id"]]
    assert panel.save_button.isEnabled() and panel.run_button.isEnabled()
    panel.shutdown()
    window.close()
    assert toplevel_watch == []


def test_add_to_todo_files_a_work_once_under_sources_to_find(app):
    panel, window, ctx, _jumps, _opened = _panel()
    toasts = []
    ctx.bus.notification_requested.connect(toasts.append)
    _build(panel)
    [source] = _cards(panel, "sources", SourceCard)
    assert source.add.text() == "Add to To-do"
    source.add.click()
    assert _wait(lambda: any("Added under Sources to find" in t.message for t in toasts))
    added = next(t for t in toasts if "Added under" in t.message)
    assert [a.label for a in (added.action,) + added.extra_actions] == ["Show", "Undo"]
    source.setFocus()
    QApplication.processEvents()
    panel.add_focused_to_find()
    assert _wait(lambda: any("Already on your list under Sources to find" in t.message for t in toasts))
    [item] = ctx.todo_service.tree()["items"]
    assert item["kind"] == "source_to_find" and "Turnout and ranked ballots" in item["title"]
    assert "Reading list: “RCV”, “voter turnout”" in item["note"]
    panel.shutdown()
    window.close()


def test_saved_list_reopens_with_its_concepts_and_results(app, monkeypatch):
    panel, window, ctx, _jumps, _opened = _panel()
    _build(panel)
    saved = ctx.reading_list_service.save_list("Ballots", panel.result["request"], panel.result)
    panel.clear()
    assert panel.boxes.terms() == [] and not _cards(panel, "ranges", RangeCard)
    panel._runners["store"].start("open_saved", list_id=saved["id"])
    assert _wait(lambda: _cards(panel, "ranges", RangeCard))
    assert [t["text"] for t in panel.boxes.terms()] == ["RCV", "voter turnout"]
    assert not panel.banner.isVisibleTo(panel)
    panel.shutdown()
    window.close()


def test_source_todo_request_format():
    request = source_todo_request({"authors": ["Smith, J."], "year": "2019", "title": "Turnout", "doi": "10.1/x",
                                   "terms": [0], "context": [{"source_id": "s1", "page": 44}]}, ["RCV"], {"s1": "Book.pdf"})
    assert request["title"] == "Find: Smith, J. (2019). Turnout"
    assert request["note"] == "Cited in Book.pdf p. 45\nReading list: “RCV”\n10.1/x"
    assert (request["link"]["ref"], request["link"]["source_id"]) == ("10.1/x", "s1")


def test_ranges_and_the_whole_list_go_to_the_todo_list(app):
    panel, window, ctx, _jumps, _opened = _panel()
    toasts = []
    ctx.bus.notification_requested.connect(toasts.append)
    assert not panel.todo_list_button.isEnabled()
    _build(panel)
    ranges = _cards(panel, "ranges", RangeCard)
    ranges[0].add.click()
    assert _wait(lambda: any("Added under Passages to read" in t.message for t in toasts))
    assert panel.todo_list_button.isEnabled()
    panel.add_list_to_todo()
    assert _wait(lambda: any("Added under Reading lists to read" in t.message for t in toasts))
    tree = ctx.todo_service.tree()
    whole = next(i for i in tree["items"] if i["kind"] == "reading_list")
    children = [i for i in tree["items"] if i["parent_id"] == whole["item_id"]]
    assert len(children) == len(ranges) + len(_cards(panel, "sources", SourceCard))
    panel.add_list_to_todo()                     # nothing new since: says so instead of duplicating
    assert _wait(lambda: any(t.message.startswith("Already on your list under Reading lists") for t in toasts))
    ranges[0].setFocus()
    QApplication.processEvents()
    assert panel._todo_selection()["kind"] == "reading_range"
    panel.shutdown()
    window.close()
