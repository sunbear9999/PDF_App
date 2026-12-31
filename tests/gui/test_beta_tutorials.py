"""The tutorials that ship with the beta, played from the first step to the last, with and without AI."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QPushButton, QWidget

from core.help import completion_watcher
from core.help.action_executor import ApprovedActionExecutor
from core.help.completion_watcher import CompletionWatcher
from core.help.content_loader import load_builtin_topics
from core.help.help_registry import HelpRegistry
from core.help.progress_store import ProgressStore
from core.help.tutorial_engine import TutorialEngine
from core.help.tutorial_registry import TutorialRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_counts import COUNTS, PROJECT_COUNTS, Count, install_counts
from core.help.walkthrough_events import EVENTS
from core.help.walkthrough_loader import WALKTHROUGHS_DIR
from core.help.walkthrough_models import DoneRoute, DoneWhen
from core.help.walkthrough_registry import WalkthroughRegistry
from core.project_manager import ProjectManager
from gui.help.walkthrough_dock import WalkthroughDock
from tests import capability_helpers as setups

APP = QApplication.instance() or QApplication([])
CORE = {"find_your_way", "first_project", "choose_setup", "notes_and_highlights", "explore_intelligence", "find_evidence",
        "connect_evidence", "argument_map", "methodology_brainstorm"}
HIGH = {"methodology_profile", "share_ppack", "write_with_quill", "search_sources",
        "chat_citations", "back_up_project"}
HERE = {path.stem for path in Path(WALKTHROUGHS_DIR).glob("*.yaml")}
NAMES = sorted((CORE | HIGH) & HERE)            # the owner may delete some in the help editor
NEEDS_MODEL = {"methodology_brainstorm", "chat_citations", "search_sources"}


def _registry() -> WalkthroughRegistry:
    registry = WalkthroughRegistry(TutorialRegistry())
    registry.load_folder(WALKTHROUGHS_DIR)
    return registry


def _spec(name):
    return _registry().get(f"core.walkthrough.{name}")


# ------------------------------------------------------------------ what is offered

def test_the_beta_offers_these():
    offered = {spec.id for spec in _registry().listed()}
    assert offered >= {f"core.walkthrough.{name}" for name in NAMES if _spec(name) is not None}


@pytest.mark.parametrize("name", NAMES)
def test_each_says_what_it_is_for(name):
    spec = _spec(name)
    assert spec.outcome and spec.subtitle and spec.minutes and spec.help and len(spec.steps) >= 4
    assert not spec.requires                    # a missing model closes a step, never the whole tutorial
    assert any(step.done_when.routes for step in spec.steps)


def test_help_pages_lead_to_every_tutorial():
    topics = HelpRegistry()
    load_builtin_topics(topics)
    linked = {name for page in topics.all_topics() for name in page.tutorial_ids}
    assert {f"core.walkthrough.{name}" for name in NAMES} <= linked


# ------------------------------------------------------------------ playing them

class Bus(QObject):
    help_action_requested = Signal(object, object)
    project_loaded = Signal(object, object)
    source_added = Signal(object, object)
    source_opened = Signal(object, object)
    intelligence_state_changed = Signal(object, object)
    todo_changed = Signal(object, object)
    plugin_loaded = Signal(str)
    plugin_unloaded = Signal(str)


@pytest.fixture
def play(tmp_path, monkeypatch):
    """Play a tutorial in the real dock; the app around it is only facts, counts and events."""
    monkeypatch.setattr(completion_watcher, "POLL_MS", 5)
    monkeypatch.setattr(completion_watcher, "TYPE_PAUSE_MS", 5)
    monkeypatch.setattr(ProgressStore, "__init__", lambda self: setattr(
        self, "_settings", QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)))
    windows = []

    def start(name, setup):
        bus, targets, registry = Bus(), UITargetRegistry(), _registry()
        facts, counts = {"project.open": True}, dict.fromkeys(COUNTS, 3)
        for step in _spec(name).steps:
            for route in step.done_when.routes:
                if route.kind == "condition":
                    facts.setdefault(route.name, False)
        for fact in facts:
            targets.register_condition(fact, lambda fact=fact: facts[fact])
        for count in COUNTS:
            targets.register_count(count, lambda count=count: Count("p", counts[count]))
        window = QMainWindow()
        line = QLineEdit(window)
        targets.register_widget("essays.title", line)
        service = SimpleNamespace(
            ui_target_registry=targets, tutorial_registry=TutorialRegistry(), walkthroughs=registry,
            progress_store=ProgressStore(),
            tutorial_engine=TutorialEngine(TutorialRegistry(), targets, ApprovedActionExecutor(targets, bus), bus))
        context = SimpleNamespace(help_service=service, bus=bus, keybinding_registry=None,
                                  capability_service=setups.capability_service(setup))
        dock = WalkthroughDock(context, window)
        window.setCentralWidget(dock)
        window.resize(480, 440)
        window.show()
        windows.append(window)
        assert dock.open(f"core.walkthrough.{name}")
        return SimpleNamespace(player=dock.player, facts=facts, counts=counts, bus=bus, line=line)

    yield start
    for window in windows:
        window.close()
        window.deleteLater()
    APP.processEvents()


def _do(game, route: DoneRoute) -> None:
    """What the app reports when the user did it."""
    if route.kind == "condition":
        game.facts[route.name] = True
    elif route.kind == "more":
        game.counts[route.name] += 1
    elif route.kind == "event":
        wanted = EVENTS[route.name]
        getattr(game.bus, wanted.signal).emit(SimpleNamespace(name=wanted.event), None)
    else:
        QTest.keyClicks(game.line, "a")


def _wait(condition) -> bool:
    for _ in range(100):
        if condition():
            return True
        QTest.qWait(10)
    return False


@pytest.mark.parametrize("name", NAMES)
def test_every_step_is_noticed_and_the_end_is_reached(play, name):
    game = play(name, setups.EVERYTHING)
    session, seen = game.player.session, []
    while not session.progress.completed:
        step = session.step
        assert step.id not in seen, "the way through goes in a circle"
        seen.append(step.id)
        QTest.qWait(15)                                     # the counts at the start are looked at
        met = any(game.facts.get(route.name, False) for route in step.done_when.routes if route.kind == "condition")
        assert session.is_done() == met, step.id
        for route in step.done_when.routes:
            _do(game, route)
        if step.done_when.routes:
            assert _wait(session.is_done), step.id
        game.player.view.next.click()
    assert seen[-1] == session.spec.steps[-1].id


@pytest.mark.parametrize("name", NAMES)
def test_it_can_be_finished_with_the_keyboard_and_without_any_model(play, name):
    """"I did this" passes every step; where a model is missing the page offers another way."""
    game = play(name, setups.NONE)
    session, view, detours = game.player.session, game.player.view, 0
    for _ in range(2 * len(session.spec.steps)):
        if session.progress.completed:
            break
        button = view.other_way if game.player.blocked and view.other_way.isVisibleTo(game.player) else view.next
        detours += button is view.other_way
        assert button.isEnabled() and button.focusPolicy() & Qt.FocusPolicy.TabFocus
        button.setFocus()
        QTest.keyClick(button, Qt.Key.Key_Space)
    assert session.progress.completed and detours == (name in NEEDS_MODEL)


# ------------------------------------------------------------------ one more of something

def test_counts_grow_with_what_is_stored(tmp_path):
    manager, targets = ProjectManager(), UITargetRegistry()
    install_counts(targets, manager, lambda: None)
    assert all(targets.count(name) is None for name in COUNTS)          # no project
    assert manager.create_project(str(tmp_path / "p.pdfproj"))
    run = manager._conn.execute
    assert {name: targets.count(name).number for name in PROJECT_COUNTS} == dict.fromkeys(PROJECT_COUNTS, 0)
    run("INSERT INTO entities (id, entity_type) VALUES ('c', 'entity.claim'), ('q', 'entity.question')")
    run("INSERT INTO view_entity_meta (view_id, entity_id, x, y) VALUES ('1', 'c', 0, 0), ('1', 'q', 0, 0)")
    run("INSERT INTO highlights (id, doc_id, page_num, rect_coords, text_content, note_content) "
        "VALUES ('h1', 'd', 0, '[]', 't', 'why'), ('h2', 'd', 0, '[]', 't', ' ')")
    run("INSERT INTO relations (id, source_id, target_id, relation_type) "
        "VALUES ('r1', 'q', 'c', 'relation.supports'), ('r2', 'q', 'c', 'relation.answers')")
    manager.upsert_essay("e", "T", "<p>12</p>")
    manager.save_chat_message("chat_dock", "user", "question")
    manager.save_chat_message("chat_dock", "ai", "answer")
    manager.save_chat_message("brainstorm_dock", "ai", "idea")
    found = {name: targets.count(name).number for name in PROJECT_COUNTS}
    assert found == {"project.sources": 0, "project.highlights": 2, "project.notes": 1, "project.cards": 2,
                     "project.claims": 1, "project.links": 2, "project.evidence_links": 1, "project.essay_text": 9,
                     "project.chat_replies": 1, "project.brainstorm_replies": 1, "project.tagged": 0,
                     "project.todos": 0, "project.todos_done": 0}
    with manager.db_lock:
        manager._conn.close()
        manager._conn = None


def test_only_growth_in_the_same_project_counts(monkeypatch):
    monkeypatch.setattr(completion_watcher, "POLL_MS", 5)
    targets, now, heard = UITargetRegistry(), [Count("a", 5)], []
    targets.register_count("project.cards", lambda: now[0])
    watcher = CompletionWatcher(targets, Bus())
    watcher.done.connect(lambda: heard.append(1))
    watcher.arm(DoneWhen((DoneRoute("more", "project.cards"),)))
    for seen in (Count("b", 9), None, Count("b", 7)):       # another project, busy, two deleted
        now[0] = seen
        watcher._look()
    assert heard == []
    now[0] = Count("b", 8)
    watcher._look()
    assert heard == [1]


def test_a_busy_project_is_asked_again_soon(monkeypatch):
    targets, now = UITargetRegistry(), [None]
    targets.register_count("project.cards", lambda: now[0])
    watcher = CompletionWatcher(targets, Bus())
    watcher.arm(DoneWhen((DoneRoute("more", "project.cards"),)))
    assert watcher._poll.interval() == completion_watcher.RETRY_MS < completion_watcher.POLL_MS
    now[0] = Count("b", 7)
    watcher._look()
    assert watcher._poll.interval() == completion_watcher.POLL_MS
    watcher.disarm()


# ------------------------------------------------------------------ listening

def test_only_the_named_control_is_listened_to(monkeypatch):
    """Listening to the whole application crashed Papyrus when a web page was being built meanwhile."""
    monkeypatch.setattr(completion_watcher, "TYPE_PAUSE_MS", 5)
    targets, heard, box = UITargetRegistry(), [], [None]
    targets.register_resolver("x.box", lambda: box[0])
    watcher = CompletionWatcher(targets, Bus())
    watcher.done.connect(lambda: heard.append(1))
    watcher.arm(DoneWhen((DoneRoute("click", "x.box"),)))   # its dock is not open yet
    window = QWidget()
    outside, box[0] = QPushButton("Other", window), QWidget(window)
    inside = QPushButton("In the box", box[0])
    window.show()
    watcher._look()
    QTest.mouseClick(outside, Qt.MouseButton.LeftButton)
    QTest.qWait(10)
    assert heard == []
    QTest.mouseClick(inside, Qt.MouseButton.LeftButton)
    QTest.qWait(10)
    assert heard == [1]
    window.close()
