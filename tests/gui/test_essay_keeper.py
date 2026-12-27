"""Essays are stored while the user writes, and never cross from one project to another."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtWebEngineWidgets")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from core.events.domains.project_events import ProjectIntent
from gui.docks import essay_dock, essay_keeper
from gui.docks.essay_dock import EssayTab

APP = QApplication.instance() or QApplication([])


class Bus(QObject):
    project_action_requested = Signal(object, object)
    project_loaded = Signal(object, object)


class Page:
    """The editor page: it answers when asked to, as the real one does later."""

    def __init__(self):
        self.text, self.changed, self.waiting = "", False, []

    def type(self, text):
        self.text, self.changed = text, True

    def runJavaScript(self, code, answer=None):
        if answer is None:
            if "setContents" in code:
                self.text, self.changed = "", False
            return
        found = self.text if code == essay_dock._CONTENT or self.changed else ""
        self.changed = self.changed and code == essay_dock._CONTENT
        self.waiting.append(lambda: answer(found))

    def answer(self):
        while self.waiting:
            self.waiting.pop(0)()


class Project:
    def __init__(self, path=""):
        self.project_filepath, self.files = path, {}

    def upsert_essay(self, essay_id, title, content):
        if self.project_filepath:
            self.files.setdefault(self.project_filepath, {})[essay_id] = {"id": essay_id, "title": title, "content": content}

    def get_essay(self, essay_id):
        return self.files.get(self.project_filepath, {}).get(essay_id)

    def get_all_essays(self):
        return list(self.files.get(self.project_filepath, {}).values())


@pytest.fixture
def desk(monkeypatch):
    def build(path):
        page, project, bus = Page(), Project(path), Bus()
        monkeypatch.setattr(EssayTab, "__init__", lambda self, *_: None)
        tab = EssayTab.__new__(EssayTab)
        QWidget.__init__(tab)
        tab.project_manager, tab._project, tab.current_essay_id, tab._title_changed = project, path, "one", False
        tab.title_input, tab.web_view = QLineEdit(), SimpleNamespace(page=lambda: page)
        tab.refresh_essay_list = lambda auto_load=False: None
        tab.load_essay = lambda essay_id: (setattr(tab, "current_essay_id", essay_id),
                                           setattr(page, "text", project.get_essay(essay_id)["content"]))
        keeper = essay_keeper.EssayKeeper(tab, bus)
        keeper._timer.stop()
        return SimpleNamespace(tab=tab, page=page, project=project, bus=bus, tick=lambda: (keeper._timer.timeout.emit(), page.answer()))
    return build


def _open(desk, path):
    desk.project.project_filepath = path
    desk.bus.project_loaded.emit(None, None)


def test_typing_is_stored_without_any_button(desk):
    desk = desk("a")
    desk.tick()
    assert desk.project.files == {}
    desk.page.type("<p>Hello</p>")
    desk.tick()
    assert desk.project.get_essay("one")["content"] == "<p>Hello</p>"
    desk.project.files.clear()
    desk.tick()
    assert desk.project.files == {}                         # nothing new, nothing written


def test_save_project_stores_at_once(desk):
    desk = desk("a")
    desk.page.type("<p>Hello</p>")
    desk.bus.project_action_requested.emit(ProjectIntent.FLUSH_UI_STATES, None)
    desk.page.answer()
    assert desk.project.get_essay("one")


def test_text_never_goes_into_another_project(desk):
    desk = desk("a")
    desk.page.type("<p>Private</p>")
    desk.tab.save_essay_state()                             # asked in a, answered in b
    _open(desk, "b")
    desk.page.answer()
    desk.tick()
    assert "b" not in desk.project.files and desk.page.text == "" and desk.tab.current_essay_id != "one"


def test_a_copy_goes_on_with_the_same_essay(desk):
    desk = desk("a")
    desk.page.type("<p>Text</p>")
    desk.tick()
    desk.project.files["copy"] = dict(desk.project.files["a"])
    _open(desk, "copy")
    assert desk.tab.current_essay_id == "one" and desk.page.text == "<p>Text</p>"


def test_text_from_before_there_was_a_project_is_kept(desk):
    desk = desk("")
    desk.page.type("<p>Early</p>")
    _open(desk, "a")
    desk.page.answer()
    assert desk.project.get_essay("one")["content"] == "<p>Early</p>"
