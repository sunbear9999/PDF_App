"""The Guided Walkthroughs dock: the list, playing one, and what stops a step or a walkthrough."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton, QWidget

from core.help import completion_watcher
from core.help.action_executor import ApprovedActionExecutor
from core.help.progress_store import ProgressStore
from core.help.tutorial_engine import TutorialEngine
from core.help.tutorial_registry import TutorialRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_registry import WalkthroughRegistry
from gui.help.walkthrough_dock import WalkthroughDock
from tests import capability_helpers as setups

APP = QApplication.instance() or QApplication([])

STEPS = [
    {"id": "add", "title": "Add a source", "text": "Add one.", "done_when": {"any": [
        {"event": "source.registered"}, {"condition": "demo.has_source"}]}},
    {"id": "press", "title": "Press Go", "text": "Press it.", "target": "demo.go", "done_when": {"click": "demo.go"}},
    {"id": "ask", "title": "Ask", "text": "Ask the model.",
     "without": {"capability": "ai.chat", "text": "Search by words instead.", "go_to": "end", "label": "Search instead"}},
    {"id": "end", "title": "The end", "text": "Bye.", "help": "core.papyrus.overview"},
]


class Bus(QObject):
    help_action_requested = Signal(object, object)
    source_added = Signal(object, object)
    project_loaded = Signal(object)
    plugin_loaded = Signal(str)
    plugin_unloaded = Signal(str)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A window with the dock and one button that the steps talk about."""
    monkeypatch.setattr(completion_watcher, "POLL_MS", 5)
    monkeypatch.setattr(ProgressStore, "__init__", lambda self: setattr(
        self, "_settings", QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)))
    stray, show = [], QWidget.setVisible

    def watched(self, visible):
        if visible and self.isWindow() and self.parent() is None and not isinstance(self, QMainWindow):
            stray.append(type(self).__name__)
        return show(self, visible)

    monkeypatch.setattr(QWidget, "setVisible", watched)
    bus, targets, tutorials = Bus(), UITargetRegistry(), TutorialRegistry()
    registry, facts = WalkthroughRegistry(tutorials), {"project.open": True, "demo.has_source": False}
    for name in facts:
        targets.register_condition(name, lambda name=name: facts[name])
    window = QMainWindow()
    go = QPushButton("Go", window)
    targets.register_widget("demo.go", go)
    registry.register_data({"id": "demo.tour", "title": "The tour", "category": "Getting started", "minutes": 5,
                            "context": "any_project", "steps": STEPS})
    registry.register_data({"id": "demo.chat", "title": "Talk to a model", "category": "Methods and AI",
                            "requires": ["ai.chat"], "steps": [{"id": "a", "title": "A", "text": "x"}]})
    registry.register_data({"id": "demo.draft", "title": "Unfinished", "status": "draft",
                            "steps": [{"id": "a", "title": "A", "text": "x"}]})
    capabilities = setups.capability_service(setups.NONE)
    service = SimpleNamespace(
        ui_target_registry=targets, tutorial_registry=tutorials, walkthroughs=registry, progress_store=ProgressStore(),
        tutorial_engine=TutorialEngine(tutorials, targets, ApprovedActionExecutor(targets, bus), bus))
    context = SimpleNamespace(help_service=service, bus=bus, capability_service=capabilities, keybinding_registry=None)
    dock = WalkthroughDock(context, window)
    window.setCentralWidget(dock)
    window.resize(480, 420)
    window.show()
    APP.processEvents()
    yield SimpleNamespace(dock=dock, window=window, bus=bus, registry=registry, facts=facts, context=context, go=go,
                          capabilities=capabilities, stray=stray, store=service.progress_store)
    service.tutorial_engine.cancel()
    window.close()
    window.deleteLater()
    APP.processEvents()


def _card(desk, walkthrough_id):
    return next(card for card in desk.dock.browser.cards if card.spec.id == walkthrough_id)


# ------------------------------------------------------------------ the list

def test_the_list_offers_what_can_be_done_and_says_what_is_missing(desk):
    assert [card.spec.id for card in desk.dock.browser.cards] == ["demo.tour", "demo.chat"]     # no draft
    assert _card(desk, "demo.tour").start.isEnabled() and "About 5 min" in _card(desk, "demo.tour").facts.text()
    chat = _card(desk, "demo.chat")
    assert not chat.start.isEnabled() and chat.notice.isVisible()
    setups.install(desk.capabilities, setups.CHAT_ONLY)
    assert _card(desk, "demo.chat").start.isEnabled() and not _card(desk, "demo.chat").notice.isVisible()
    assert desk.stray == []


def test_searching_the_list(desk):
    desk.dock.browser.search.setText("model")
    assert [card.spec.id for card in desk.dock.browser.cards] == ["demo.chat"]
    desk.dock.browser.search.setText("zebra")
    assert desk.dock.browser.cards == []


def test_a_draft_cannot_be_opened_by_its_id(desk):
    assert not desk.dock.open("demo.draft") and not desk.dock.open("demo.none") and desk.dock.player is None


def test_a_broken_plugin_walkthrough_is_named_with_the_reason(desk):
    desk.registry.register_data({"id": "plug.bad", "title": "Bad"}, "plug")
    desk.bus.plugin_loaded.emit("plug")
    text = desk.dock.browser.problems.text()
    assert "plug.bad" in text and "plugin plug" in text and len(desk.dock.browser.cards) == 2


# ------------------------------------------------------------------ playing

def test_each_route_finishes_its_step(desk):
    _card(desk, "demo.tour").start.click()
    player = desk.dock.player
    assert player.view.next.text() == "I did this" and player.view.skip.isVisible() and not player.view.done_mark.isVisible()
    desk.bus.source_added.emit(None, None)
    assert player.view.done_mark.isVisible() and player.current_step.id == "add"        # it waits for the reader
    player.view.next.click()
    assert player.current_step.id == "press" and not player.view.done_mark.isVisible()
    QTest.keyClick(desk.go, Qt.Key.Key_Space)
    QTest.qWait(20)
    assert player.view.done_mark.isVisible()


def test_a_condition_already_true_counts(desk):
    desk.facts["demo.has_source"] = True
    desk.dock.open("demo.tour")
    QTest.qWait(40)
    assert desk.dock.player.view.done_mark.isVisible()


def test_nothing_is_watched_while_the_dock_is_hidden(desk):
    desk.dock.open("demo.tour")
    assert desk.dock.player.watcher.armed
    desk.dock.hide()
    assert not desk.dock.player.watcher.armed
    desk.dock.show()
    assert desk.dock.player.watcher.armed


def test_the_way_round_a_missing_model(desk):
    desk.dock.open("demo.tour")
    player = desk.dock.player
    player.go_to_step(2)
    assert player.view.missing.isVisible() and player.view.other_way.text() == "Search instead"
    player.view.other_way.click()
    assert player.current_step.id == "end" and not player.view.missing.isVisible()
    player.go_to_step(2)
    setups.install(desk.capabilities, setups.CHAT_ONLY)
    assert not player.view.missing.isVisible() and not player.view.other_way.isVisible()


def test_a_walkthrough_says_when_it_needs_a_project(desk):
    desk.facts["project.open"] = False
    desk.dock.open("demo.tour")
    assert desk.dock.player.view.context_box.isVisible()
    desk.facts["project.open"] = True
    desk.bus.project_loaded.emit(None)
    assert not desk.dock.player.view.context_box.isVisible()


def test_showing_where_opens_nothing_and_ends_with_the_step(desk):
    desk.dock.open("demo.tour")
    player, engine = desk.dock.player, desk.context.help_service.tutorial_engine
    player.go_to_step(1)
    assert player.view.show_where.isVisible() and player.show_where() and engine.current_step.target_id == "demo.go"
    player.go_next()
    assert engine.current_step is None


def test_help_opens_the_page_of_the_step(desk):
    asked = []
    desk.bus.help_action_requested.connect(lambda _intent, payload: asked.append(payload.topic_id))
    desk.dock.open("demo.tour")
    assert not desk.dock.player.view.help_button.isVisible()
    desk.dock.player.go_to_step(3)
    desk.dock.player.view.help_button.click()
    assert asked == ["core.papyrus.overview"]


# ------------------------------------------------------------------ coming back

def test_the_dock_opens_again_where_the_reader_was(desk):
    desk.dock.open("demo.tour")
    desk.dock.player.go_next()
    again = WalkthroughDock(desk.context, desk.window)
    assert again.player.current_step.id == "press"
    again.show_list()
    card = next(card for card in again.browser.cards if card.spec.id == "demo.tour")
    assert card.start.text() == "Continue" and "step 2 of 4" in card.facts.text()
    assert WalkthroughDock(desk.context, desk.window).player is None                     # the list was last


def test_finishing_is_remembered(desk):
    desk.dock.open("demo.tour")
    for _ in range(4):
        desk.dock.player.go_next()
    assert desk.dock.player.view.completed_box.isVisible()
    desk.dock.show_list()
    assert "Finished" in _card(desk, "demo.tour").facts.text() and _card(desk, "demo.tour").start.text() == "Open again"


def test_a_removed_plugin_closes_its_walkthrough(desk):
    desk.registry.register_data({"id": "plug.tour", "title": "T", "steps": STEPS[-1:]}, "plug")
    desk.dock.open("plug.tour")
    desk.registry.remove_by_plugin("plug")
    desk.bus.plugin_unloaded.emit("plug")
    assert desk.dock.player is None and desk.dock.browser.isVisible()


# ------------------------------------------------------------------ small windows

def test_next_stays_in_view_in_a_low_dock(desk):
    from gui.utils.window_fit import FitScrollArea
    long = {"id": "demo.long", "title": "Long", "steps": [{"id": "a", "title": "A", "text": "Words and words. " * 400}]}
    desk.registry.register_data(long)
    desk.dock.open("demo.long")
    area = FitScrollArea(desk.window.takeCentralWidget(), desk.window)
    desk.window.setCentralWidget(area)
    desk.window.resize(370, 410)                            # what is left beside other docks at 960 x 493
    QTest.qWait(20)
    button = desk.dock.player.view.next
    bottom = button.mapTo(desk.window, button.rect().bottomLeft()).y()
    assert area.verticalScrollBar().maximum() == 0 and 0 < bottom <= desk.window.height()
    assert area.horizontalScrollBar().maximum() == 0
