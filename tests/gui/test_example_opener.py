"""Opening the example project opens its guided tutorial, at the user's place in that copy."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.help.walkthrough_loader import EXAMPLE_ID, WALKTHROUGHS_DIR
from core.help.walkthrough_models import WalkthroughProgress
from core.help.walkthrough_registry import DRAFTS_ENV, WalkthroughRegistry
from gui.help import example_opener

APP = QApplication.instance() or QApplication([])
WIDER = "core.walkthrough.example_look_wider"


class Example(QObject):
    changed = Signal()
    copy = None

    def is_open(self): return self.copy is not None
    def open_copy(self): return self.copy

    def load(self, copy):
        self.copy = copy
        self.changed.emit()


class Store:
    last, places = "", {}

    def place_for(self, _spec): return self
    def load_walkthrough(self, spec): return self.places.get(spec.id, WalkthroughProgress())
    def last_walkthrough(self): return self.last


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setattr(example_opener, "SETTLE_MS", 1)
    monkeypatch.delenv(DRAFTS_ENV, raising=False)
    registry = WalkthroughRegistry()
    registry.example_included = lambda: True
    registry.example_drafts = True
    registry.load_folder(WALKTHROUGHS_DIR)
    example, store, shown = Example(), Store(), []
    store.places = {}
    opener = example_opener.ExampleTutorialOpener(SimpleNamespace(
        example_project_service=example, help_service=SimpleNamespace(walkthroughs=registry, progress_store=store)), shown.append)
    yield SimpleNamespace(example=example, store=store, shown=shown, opener=opener, registry=registry)
    opener.shutdown()


def test_each_copy_that_opens_brings_the_tutorial_and_other_projects_do_not(desk):
    desk.example.load("one")
    QTest.qWait(30)
    desk.example.changed.emit()                         # busy, or the same project loaded again
    QTest.qWait(30)
    assert desk.shown == [EXAMPLE_ID]
    desk.example.load(None)                             # the user's own project
    QTest.qWait(30)
    assert desk.shown == [EXAMPLE_ID]
    desk.example.load("two")
    QTest.qWait(30)
    assert desk.shown == [EXAMPLE_ID] * 2


def test_it_goes_on_where_the_user_was(desk):
    assert desk.opener.part() == EXAMPLE_ID
    desk.store.last = WIDER
    assert desk.opener.part() == EXAMPLE_ID             # on screen for another copy; not begun in this one
    desk.store.places = {WIDER: WalkthroughProgress(step_id="follow")}
    assert desk.opener.part() == WIDER
    desk.store.last, desk.store.places = "", {EXAMPLE_ID: WalkthroughProgress(completed=True)}
    assert desk.opener.part() == WIDER
    desk.store.places = {spec.id: WalkthroughProgress(completed=True) for spec in desk.registry.all()}
    assert desk.opener.part() == ""


def test_what_the_user_chose_meanwhile_stays(desk):
    desk.example.load("one")
    desk.opener.forget()
    QTest.qWait(30)
    assert desk.shown == []


def test_drafts_of_the_example_are_for_the_author_only(desk):
    drafts = {spec.id for spec in desk.registry.all() if spec.context == "example_project" and spec.status == "draft"}
    assert all(desk.registry.get(key).title.endswith("(draft)") for key in drafts)
    desk.registry.example_drafts = False                # as in the packaged program
    assert all(desk.registry.get(key) is None for key in drafts)
