"""Plays the four parts of the example tutorial to the end, on a copy of the project that ships.

What a user does is imitated by its trace in the project (a new note, a changed text, one more link),
so these tests say whether each step notices it. The controls themselves are tested where they live.
"""
from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QMainWindow, QScrollArea, QVBoxLayout, QWidget

import example_project_helpers as example
from core.help import completion_watcher
from core.help.progress_store import ProgressStore
from core.help.project_progress import ProjectProgress
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_counts import JUMPS, NOTES_OPENED, Count, install_counts
from core.help.walkthrough_loader import WALKTHROUGHS_DIR, load_walkthrough_file
from core.project_manager import ProjectManager
from core.services.example_project import objects, working_copy
from core.services.example_project.bundle import ExampleError, object_names, read_bundle
from core.services.scratchpad_service import METADATA_KEY
from gui.help.example_objects import NOT_THERE
from gui.help.walkthrough_cards import TickRow
from gui.help.walkthrough_player import WalkthroughPlayer
from gui.utils.button_fit import keep_buttons_whole
from gui.utils.window_fit import fit_dock
from tests import capability_helpers as setups

APP = QApplication.instance() or QApplication([])
try:
    BUNDLE = read_bundle()
except ExampleError as reason:
    pytest.skip(f"no example project here: {reason}", allow_module_level=True)

PARTS = ("example_project", "example_look_wider", "example_new_literature", "example_write_up")
COMPUTERS = {"nothing": setups.NONE, "embedding": setups.EMBEDDINGS_ONLY, "extraction": setups.SMALL_ONLY,
             "generative": setups.CHAT_ONLY, "everything": setups.EVERYTHING}
# What only some computers can do: the step a user is sent past, or away from, without it.
NEEDS_MORE = {"meaning": {"embedding", "everything"}, "ask": {"generative", "everything"},
              "suggested": {"generative", "everything"}}
LINK = ("INSERT INTO relations (id, source_id, target_id, relation_type) "
        "SELECT 'new-' || COUNT(*), '{card}', '{claim}', 'relation.supports' FROM relations")


class Bus(QObject):
    help_action_requested = Signal(object, object)
    document_action_requested = Signal(object, object)
    project_loaded = Signal(object)


class Example(QObject):
    """The example service, for a copy that is open already."""
    changed = Signal()

    def __init__(self, manager, names):
        super().__init__()
        self._pm, self._names = manager, names

    def is_open(self): return True
    def open_copy(self): return self._pm.project_filepath
    def label(self, name): return self._names[name].get("label", name)

    def find(self, name):
        entry = self._names[name]
        with self._pm.db_lock:
            return objects.find(self._pm._conn, entry["kind"], entry["id"])


@pytest.fixture(scope="module")
def shipped(tmp_path_factory):
    return working_copy.make_copy(BUNDLE, tmp_path_factory.mktemp("example"))


@pytest.fixture
def desk(shipped, tmp_path, monkeypatch):
    monkeypatch.setattr(completion_watcher, "POLL_MS", 5)
    path = shipped.with_name(f"{tmp_path.name}.pdfproj")
    shutil.copyfile(shipped, path)
    manager = ProjectManager()
    assert manager.load_project(str(path)), manager.last_error
    targets, seen, facts = UITargetRegistry(), {JUMPS: 0, NOTES_OPENED: 0}, set()
    install_counts(targets, manager, lambda: None)
    for name in seen:
        targets.register_count(name, lambda name=name: Count(name, seen[name]))
    for family in ("dock_open", "window_open", "intel_view", "research_tab"):
        targets.register_condition_family(family, lambda item, family=family: f"{family}.{item}" in facts)
    targets.register_condition("explorer.tag_folders_on", lambda: "folders" in facts)
    store = ProgressStore.__new__(ProgressStore)
    store._settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    store.in_project = ProjectProgress(manager, lambda: True)
    window, names = QMainWindow(), object_names(BUNDLE.folder)
    service = SimpleNamespace(ui_target_registry=targets, progress_store=store, tutorial_engine=None)

    def play(part, facts_of_computer=setups.NONE):
        spec, errors = load_walkthrough_file(f"{WALKTHROUGHS_DIR}/{part}.yaml")
        assert not errors
        context = SimpleNamespace(help_service=service, bus=Bus(), keybinding_registry=None, viewer=None,
                                  capability_service=setups.capability_service(facts_of_computer),
                                  example_project_service=Example(manager, names))
        old = window.takeCentralWidget()
        if old is not None:
            old.shutdown()
        player = WalkthroughPlayer(context, spec, window)
        window.setCentralWidget(player)
        keep_buttons_whole(player)                                  # as every dock does
        window.show()
        APP.processEvents()
        return player
    yield SimpleNamespace(play=play, pm=manager, seen=seen, facts=facts, names=names, window=window, path=path)
    if window.centralWidget() is not None:
        window.centralWidget().shutdown()
    window.close()
    example.close(manager)
    path.unlink()


def _do(desk, step):
    """Leave the trace of the thing the step asks for."""
    pm = desk.pm

    def run(sql, *values):
        with pm.db_lock:
            pm._conn.execute(sql, values)
            pm._conn.commit()
    for route in step.done_when.routes:
        if route.kind == "condition":
            desk.facts.add("folders" if route.name == "explorer.tag_folders_on" else route.name)
        elif route.name in desk.seen:
            desk.seen[route.name] += 1
        elif route.name == "scratchpad.text":
            pads = json.loads(pm.get_metadata(METADATA_KEY, ""))
            pads["pads"][0]["text"] += f" More at {step.id}."
            pm.set_metadata(METADATA_KEY, json.dumps(pads))
        elif route.name == "note.texts":
            run("UPDATE highlights SET note_content = note_content || ' in most cities' WHERE id = ?",
                desk.names["trees-lower-lst"]["id"])
        elif route.name == "project.notes":
            run("INSERT INTO highlights (id, doc_id, page_num, rect_coords, text_content, note_content) "
                "SELECT 'h-' || COUNT(*), 'd', 0, '[]', 't', 'why' FROM highlights")
        elif route.name == "project.todos":
            run("INSERT OR IGNORE INTO todo_lists (list_id, title, created_at, updated_at) VALUES ('l', 'L', '', '')")
            run("INSERT INTO todo_items (item_id, list_id, title, created_at, updated_at) "
                "SELECT 't-' || COUNT(*), 'l', 'x', '', '' FROM todo_items")
        elif route.name == "project.todos_done":
            run("UPDATE todo_items SET status = 'done'")
        elif route.name in ("project.evidence_sources", "project.evidence_links"):
            run("INSERT OR IGNORE INTO entities (id, entity_type, properties) VALUES ('from-li', 'entity.quote', ?)",
                json.dumps({"canonical_source_id": desk.names["paper-li"]["id"]}))
            run(LINK.format(card="from-li", claim=desk.names["main-claim"]["id"]))
        elif route.name == "project.sources":
            run("INSERT INTO sources (id, path, title) VALUES ('new', '/new.pdf', 'new')")
        elif route.name == "project.essay_text":
            pm.upsert_essay("e", "T", "<p>Trees cool cities, mostly.</p>")
        elif route.name == "project.brainstorm_replies":
            pm.save_chat_message("brainstorm_dock", "ai", "idea")
        elif route.kind != "type":
            raise AssertionError(f"no imitation of {route}")


def _wait(condition, ms=1500):
    for _ in range(ms // 5):
        if condition():
            return True
        QTest.qWait(5)
    return condition()


def _play_to_the_end(desk, player):
    """Do what each step asks, take the other way when it is offered; the ids of the steps in order."""
    visited = []
    while not player.session.progress.completed:
        step = player.current_step
        assert step.id not in visited, "going round in circles"
        visited.append(step.id)
        if player.blocked and player.view.other_way.isVisible():
            player.view.other_way.click()
            continue
        if step.done_when.routes and not all(route.kind == "type" for route in step.done_when.routes):
            assert _wait(lambda: len(player.watcher._start) == sum(
                route.kind in ("more", "changed") for route in step.done_when.routes))
            assert not player.session.is_done(), f"{step.id} was done before anything happened"
            _do(desk, step)
            assert _wait(player.session.is_done), f"{step.id} did not notice what was done"
        player.view.next.click()
    return visited


@pytest.mark.parametrize("computer", COMPUTERS)
@pytest.mark.parametrize("part", PARTS)
def test_every_part_can_be_finished_on_every_computer(desk, part, computer):
    player = desk.play(part, COMPUTERS[computer])
    steps = player._spec.steps
    visited = _play_to_the_end(desk, player)
    assert visited[-1] == steps[-1].id
    assert visited == [step.id for step in steps]
    for step in steps:
        available = NEEDS_MORE.get(step.id)
        assert (available is None) == (not step.needs), f"{step.id}: say who can do it in NEEDS_MORE"
        assert step.without is not None or not step.needs


@pytest.mark.parametrize("part", (PARTS[0], PARTS[3]))
def test_the_first_and_last_part_never_ask_for_a_model_or_the_internet(desk, part):
    assert all(step.needs == [] and not step.internet for step in desk.play(part)._spec.steps)


def test_searching_by_meaning_is_offered_where_it_helps_and_never_required(desk):
    player = desk.play(PARTS[0])
    player.session.go_to_step("find")
    view = player.view
    assert view.missing.isVisible() and view.missing.link.isVisible() and "Nomic Embed Text" in view.missing_text.text()
    assert not view.other_way.isVisible() and view.next.isEnabled()
    player = desk.play(PARTS[0], setups.EMBEDDINGS_ONLY)
    assert player.current_step.id == "find" and not player.blocked
    assert player.view.missing.text.text() == ("Works better with Ollama with the embedding model Nomic Embed Text. "
                                               "Installed and ready on this computer.")


@pytest.mark.parametrize("computer", COMPUTERS)
def test_the_methods_books_are_shown_to_everybody_before_a_model_is_mentioned(desk, computer):
    visited = _play_to_the_end(desk, desk.play(PARTS[1], COMPUTERS[computer]))
    assert "by_hand" in visited and ("ask" not in visited or visited.index("by_hand") < visited.index("ask"))


def test_each_thing_a_step_shows_is_in_the_project(desk):
    for part in PARTS:
        for step in desk.play(part)._spec.steps:
            if step.object:
                assert objects.find(desk.pm._conn, desk.names[step.object]["kind"], desk.names[step.object]["id"]), step.object


def test_a_deleted_card_is_explained_and_stops_nothing(desk):
    with desk.pm.db_lock:
        desk.pm._conn.execute("DELETE FROM entities WHERE id = ?", (desk.names["main-claim"]["id"],))
        desk.pm._conn.commit()
    player = desk.play(PARTS[0])
    player.session.go_to_step("strength")
    player.view.show_object.click()
    assert player.view.status.text() == NOT_THERE
    player.view.next.click()
    assert player.current_step.id == "gap"


def test_done_beforehand_or_skipped_or_undone(desk):
    player = desk.play(PARTS[0])
    player.session.go_to_step("gap")
    _wait(lambda: player.watcher._start)
    player.view.next.click()                                        # "I did this": the task was there already
    assert player.session.is_done("gap") and player.current_step.id == "find"
    player.view.skip.click()
    assert not player.session.is_done("find") and player.current_step.id == "connect"
    _wait(lambda: player.watcher._start)
    _do(desk, player.current_step)
    assert _wait(player.session.is_done)
    with desk.pm.db_lock:
        desk.pm._conn.execute("DELETE FROM relations WHERE source_id = 'from-li'")
        desk.pm._conn.commit()
    QTest.qWait(30)
    assert player.session.is_done("connect")                        # undoing it does not take the step back


def test_stopping_and_coming_back(desk):
    player = desk.play(PARTS[0])
    player.session.go_to_step("map")
    player.session.mark_done()
    assert desk.play(PARTS[0]).current_step.id == "map" and desk.play(PARTS[0]).session.is_done("map")
    before = desk.pm._conn.execute("SELECT COUNT(*) FROM highlights").fetchone()
    desk.play(PARTS[0]).reset_progress()                            # restarting the tutorial keeps the research
    assert desk.play(PARTS[0]).current_step.id == "start"
    assert desk.pm._conn.execute("SELECT COUNT(*) FROM highlights").fetchone() == before


@pytest.mark.parametrize("points", (9, 14, 18))
def test_each_step_fits_a_small_window_with_larger_letters(desk, points):
    """960×493 is what a small laptop leaves; 14 and 18 points stand for 150 and 200 % scaling."""
    for part in PARTS:
        player = desk.play(part)
        font = player.font()
        font.setPointSize(points)
        player.setFont(font)
        dock = QDockWidget(desk.window)
        host = QWidget(dock)
        QVBoxLayout(host).addWidget(player)
        dock.setWidget(host)
        fit_dock(dock)                                              # what the dock manager does with every dock
        dock.setFloating(True)
        dock.resize(420, 400)
        dock.show()
        outer = host.findChild(QScrollArea)
        for number in range(len(player._spec.steps)):
            player.go_to_step(number)
            assert _wait(lambda: player.view.scroll.horizontalScrollBar().maximum() == 0), player.current_step.id
            for button in (player.view.next, player.view.prev):
                outer.ensureWidgetVisible(button)
                assert button.visibleRegion().boundingRect().size() == button.size(), player.current_step.id
        player.shutdown()
        dock.close()


def test_a_long_line_to_tick_wraps_and_can_be_clicked(desk):
    player = desk.play(PARTS[2])
    player.session.go_to_step("decide")
    desk.window.resize(320, 500)
    row = player.view.check_box.findChildren(TickRow)[1]
    assert _wait(lambda: row.label.height() > 1.5 * row.label.fontMetrics().height())
    QTest.mouseClick(row.label, Qt.MouseButton.LeftButton)
    assert row.box.isChecked() and row.box.accessibleName() == row.label.text()


def test_with_the_keyboard_alone(desk):
    player = desk.play(PARTS[0])
    player.view.next.setFocus()
    QTest.keyClick(player.view.next, Qt.Key.Key_Space)
    assert player.current_step.id == "prepared"
    player.session.go_to_step("question")
    player.view.hint_button.setFocus()
    for _ in player.current_step.hints:
        QTest.keyClick(player.view.hint_button, Qt.Key.Key_Space)
    assert "Hint 2" in player.view.hints.text() and not player.view.hint_button.isVisible()
    for name in ("next", "prev", "skip", "show_where", "hint_button", "show_object", "help_button", "jump", "other_way"):
        assert getattr(player.view, name).focusPolicy() & Qt.FocusPolicy.TabFocus, name
