"""Walkthrough definitions, registry, progress, and noticing that a step was done. No window."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget

from core.help import completion_watcher
from core.help.completion_watcher import CompletionWatcher
from core.help.models import TutorialDefinition, TutorialStep
from core.help.progress_store import ProgressStore
from core.help.tutorial_registry import TutorialRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_checker import check_file, check_spec, drafts_in, known_names
from core.help.walkthrough_loader import (
    RESEARCH_ID, WALKTHROUGHS_DIR, load_research_walkthrough, parse_walkthrough,
)
from core.help.walkthrough_models import DoneRoute, DoneWhen, WalkthroughProgress
from core.help.walkthrough_registry import WalkthroughRegistry
from core.help.walkthrough_session import WalkthroughSession
from core.help.walkthrough_validation import validate_walkthrough_data

APP = QApplication.instance() or QApplication([])


def _data(**changes) -> dict:
    return {"id": "demo.first", "title": "First", "steps": [
        {"id": "a", "title": "A", "text": "Do A", "target": "toolbar.project_btn"},
        {"id": "b", "title": "B", "text": "Do B"},
        {"id": "c", "title": "C", "text": "Do C"}], **changes}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(ProgressStore, "__init__", lambda self: setattr(
        self, "_settings", QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)))
    return ProgressStore()


# ------------------------------------------------------------------ definitions

def test_short_names_and_defaults():
    spec = parse_walkthrough(_data())
    step = spec.steps[0]
    assert (step.body, step.target_id, step.short_title) == ("Do A", "toolbar.project_btn", "A")
    assert parse_walkthrough(_data(steps=[{"id": "a", "title": "A", "text": "Press {ui:Go}"}])).steps[0].body == "Press **Go**"
    assert not step.done_when.routes and step.skippable and validate_walkthrough_data(_data()) == []


@pytest.mark.parametrize("step, message", [
    ({"done_when": {"event": "os.system"}}, "unknown event"),
    ({"done_when": {"more": "project.secrets"}}, "unknown count"),
    ({"done_when": {"run": "print(1)"}}, "each route is one of"),
    ({"done_when": {"any": []}}, "at least one route"),
    ({"done_when": {"any": [{"event": "source.opened"}], "all": []}}, "not both"),
    ({"next": "nowhere"}, "unknown step"),
    ({"without": {"capability": "ai.chat", "go_to": "nowhere"}}, "unknown step"),
    ({"without": {"text": "x"}}, "needs a 'capability'"),
    ({"before_actions": [{"type": "delete_source"}]}, "unapproved type"),
    ({"status": "secret"}, "ready or draft"),
])
def test_a_definition_can_only_name_what_is_allowed(step, message):
    data = _data()
    data["steps"][0].update(step)
    assert any(message in error for error in validate_walkthrough_data(data))


def test_a_ready_step_cannot_lead_to_a_draft():
    data = _data()
    data["steps"][0]["next"] = "c"
    data["steps"][2]["status"] = "draft"
    assert any("draft step 'c'" in error for error in validate_walkthrough_data(data))


def test_the_built_in_walkthroughs_name_only_things_that_exist():
    from pathlib import Path
    known = known_names()
    files = sorted(Path(WALKTHROUGHS_DIR).glob("*.yaml"))
    assert files and {path.name: check_file(str(path), known) for path in files if check_file(str(path), known)} == {}


def test_the_checker_names_each_mistake(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("""
id: demo.bad
title: Bad
minuts: 5
help: [no.such.page]
requires: [ai.telepathy]
steps:
  - {id: a, title: A, text: x, target: toolbar.no_such_btn, done_when: {condition: moon.is_full}, help: nope}
  - {id: b, title: B, text: x, target: research.tab_button.3, done_when: {condition: dock_open.notes}, status: draft}
  - {id: c, title: C, text: x, before_actions: [{type: open_dock, dock_id: kitchen}]}
""", encoding="utf-8")
    text = "\n".join(check_file(str(path), known_names()))
    for mistake in ("minuts", "no.such.page", "ai.telepathy", "toolbar.no_such_btn", "moon.is_full", "'nope'", "kitchen"):
        assert mistake in text
    assert "Step 'b'" not in text


# ------------------------------------------------------------------ registry

def test_drafts_never_reach_a_user(monkeypatch):
    registry = WalkthroughRegistry()
    assert registry.register_data(_data(id="demo.draft", status="draft"))
    partly = _data(id="demo.partly")
    partly["steps"][1]["status"] = "draft"
    assert registry.register_data(partly)
    assert [spec.id for spec in registry.listed()] == ["demo.partly"] and registry.get("demo.draft") is None
    assert [step.id for step in registry.get("demo.partly").steps] == ["a", "c"]
    assert drafts_in(registry.all()[1]) == ["b"]
    monkeypatch.setenv("PAPYRUS_WALKTHROUGH_DRAFTS", "1")
    assert len(registry.listed()) == 2 and len(registry.get("demo.partly").steps) == 3


def test_no_built_in_draft_or_hidden_feature_is_offered():
    registry = WalkthroughRegistry()
    registry.load_folder(WALKTHROUGHS_DIR)
    assert registry.problems == []
    ids = {spec.id for spec in registry.listed()}
    assert RESEARCH_ID in ids and "core.walkthrough.example_project" not in ids
    assert all(not drafts_in(spec) for spec in registry.listed())
    assert len(load_research_walkthrough().steps) == 11


def test_a_bad_plugin_definition_is_reported_and_the_rest_kept():
    registry = WalkthroughRegistry()
    assert registry.register_data(_data(id="plug.good"), "plug")
    assert not registry.register_data(_data(id="plug.good"), "plug")            # taken
    assert not registry.register_data(_data(id="core.stolen"), "plug")          # not its own name
    assert not registry.register_data({"id": "plug.empty"}, "plug")
    assert not registry.register_data("nonsense", "plug")
    registry.capability_known = lambda name: name == "ai.chat"
    assert not registry.register_data(_data(id="plug.needy", requires=["plug.gone"]), "plug")
    assert [spec.id for spec in registry.listed()] == ["plug.good"] and len(registry.problems) == 5
    registry.remove_by_plugin("plug")
    assert registry.listed() == [] and registry.problems == []


def test_older_tutorials_play_in_the_same_place():
    tutorials = TutorialRegistry()
    tutorials.register(TutorialDefinition("plug.old", "Old", plugin_id="plug", steps=[
        TutorialStep("one", "dock.notes", "## Look here\n\nThese are notes.")]))
    spec = WalkthroughRegistry(tutorials).get("plug.old")
    assert (spec.steps[0].title, spec.steps[0].body, spec.plugin_id) == ("Look here", "These are notes.", "plug")


def test_a_capability_that_is_hidden_hides_its_walkthrough():
    registry = WalkthroughRegistry()
    registry.register_data(_data(requires=["ai.research_agent"]))
    registry.capability_hidden = lambda name: name == "ai.research_agent"
    assert registry.listed() == [] and registry.get("demo.first") is None


# ------------------------------------------------------------------ progress

def test_progress_survives_a_new_version(store):
    session = WalkthroughSession(parse_walkthrough(_data()), store)
    session.next()
    session.next()
    assert session.step.id == "c"
    changed = _data(version=2)                          # a step added in front, "b" removed, "c" moved up
    changed["steps"] = [{"id": "new", "title": "N", "text": "N"}, changed["steps"][2], changed["steps"][0]]
    later = WalkthroughSession(parse_walkthrough(changed), store)
    assert later.step.id == "c" and later.progress.done == {"a"}
    changed["steps"].pop(1)                             # the step the user was on is gone
    assert WalkthroughSession(parse_walkthrough(changed), store).step.id == "new"


def test_the_owners_old_progress_is_kept(store):
    """Saved as a position before step ids were; steps may since have been added in front."""
    store._settings.setValue(f"help/walkthrough/{RESEARCH_ID}/step_index", 4)
    store._settings.setValue(f"help/walkthrough/{RESEARCH_ID}/checked_ids", ["intro.read_disclaimer"])
    session = WalkthroughSession(load_research_walkthrough(), store)
    assert session.step.id == "import_prepare" and session.is_done("find_sources")
    assert not session.is_done("import_prepare") and session.progress.checked == {"intro.read_disclaimer"}


def test_a_tutorial_finished_earlier_stays_finished_until_reset(store):
    spec = parse_walkthrough(_data())
    store.mark_completed(spec.id)
    session = WalkthroughSession(spec, store)
    assert session.progress.completed
    session.reset()
    assert not store.load_walkthrough(spec).started


def test_skipping_detours_and_finishing(store):
    data = _data()
    data["steps"][0]["next"] = "c"
    session, ends = WalkthroughSession(parse_walkthrough(data), store), []
    session.finished.connect(ends.append)
    session.next(done=False)                            # skipped, and past "b"
    assert session.step.id == "c" and session.progress.done == set() and session.is_last
    session.back()
    assert session.step.id == "a"                       # back the way the user came, not to "b"
    session.go_to_step("c")
    session.next()
    session.next()
    assert ends == ["demo.first"] and session.progress.completed


def test_reset_clears_every_walkthrough(store):
    store.save_walkthrough("x.y", WalkthroughProgress("a", {"a"}, {"a.b"}, True, "1"))
    store.mark_completed("x.y")
    store.reset_all_walkthroughs()
    spec = parse_walkthrough(_data(id="x.y"))
    assert not store.load_walkthrough(spec).started


# ------------------------------------------------------------------ noticing

class Bus(QObject):
    source_added = Signal(object, object)
    intelligence_state_changed = Signal(object, object)


@pytest.fixture
def watch(monkeypatch):
    monkeypatch.setattr(completion_watcher, "POLL_MS", 5)
    monkeypatch.setattr(completion_watcher, "TYPE_PAUSE_MS", 5)
    window, targets, bus = QWidget(), UITargetRegistry(), Bus()
    button, line = QPushButton("Go", window), QLineEdit(window)
    line.move(0, 40)
    targets.register_widget("x.button", button)
    targets.register_widget("x.line", line)
    watcher, heard = CompletionWatcher(targets, bus), []
    watcher._poll.setInterval(5)
    watcher.done.connect(lambda: heard.append(1))
    window.show()
    yield SimpleNamespace(watcher=watcher, heard=heard, bus=bus, targets=targets, button=button, line=line, window=window)
    watcher.disarm()
    window.close()


def _done(*routes, every=False) -> DoneWhen:
    return DoneWhen(tuple(DoneRoute(*route) for route in routes), every)


def test_an_event_finishes_a_step_once(watch):
    watch.watcher.arm(_done(("event", "source.registered"), ("event", "finding.reviewed")))
    watch.bus.intelligence_state_changed.emit(SimpleNamespace(name="KNOWLEDGE_REVIEWED"), None)
    assert watch.heard == []                                                    # another event of that signal
    watch.bus.source_added.emit(SimpleNamespace(name="ADDED"), None)
    watch.bus.source_added.emit(SimpleNamespace(name="ADDED"), None)
    assert watch.heard == [1] and not watch.watcher.armed


def test_all_routes_may_happen_in_any_order(watch):
    ready = []
    watch.targets.register_condition("x.ready", lambda: bool(ready))
    watch.watcher.arm(_done(("condition", "x.ready"), ("event", "source.registered"), every=True))
    watch.bus.source_added.emit(None, None)
    QTest.qWait(20)
    assert watch.heard == []
    ready.append(1)
    QTest.qWait(40)
    assert watch.heard == [1]


def test_mouse_and_keyboard_both_count(watch):
    watch.watcher.arm(_done(("click", "x.button")))
    QTest.mouseClick(watch.line, Qt.MouseButton.LeftButton)
    QTest.qWait(10)
    assert watch.heard == []
    QTest.mouseClick(watch.button, Qt.MouseButton.LeftButton)
    QTest.qWait(10)
    watch.watcher.arm(_done(("click", "x.button")))
    QTest.keyClick(watch.button, Qt.Key.Key_Space)
    QTest.qWait(10)
    assert watch.heard == [1, 1]


def test_typing_counts_after_a_pause(watch):
    watch.watcher.arm(_done(("type", "x.line")))
    QTest.keyClicks(watch.line, "ab")
    QTest.qWait(40)
    assert watch.heard == [1]


def test_an_unknown_condition_never_counts(watch):
    watch.watcher.arm(_done(("condition", "x.button")))                         # a visible target, not a condition
    QTest.qWait(30)
    assert watch.heard == []


def test_nothing_is_heard_after_the_step_changed(watch):
    watch.watcher.arm(_done(("event", "source.registered")))
    watch.watcher.disarm()
    watch.bus.source_added.emit(None, None)
    assert watch.heard == []


def test_check_spec_accepts_what_the_registry_offers():
    registry, known = WalkthroughRegistry(), known_names()
    registry.load_folder(WALKTHROUGHS_DIR)
    assert [problem for spec in registry.all() for problem in check_spec(spec, known)] == []
