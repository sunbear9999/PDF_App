"""Each copy of the example has its own place in the tutorial, and steps notice what changed in the project."""
import json
import shutil
from types import SimpleNamespace

import pytest

import example_project_helpers as example
from core.help import completion_watcher, walkthrough_counts
from core.help.progress_store import ProgressStore
from core.help.project_progress import KEY, ProjectProgress
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_loader import parse_walkthrough
from core.help.walkthrough_models import DoneRoute, DoneWhen
from core.help.walkthrough_session import WalkthroughSession
from core.help.walkthrough_texts import Texts, changed
from core.help.walkthrough_validation import validate_walkthrough_data
from core.project_manager import ProjectManager
from core.services.scratchpad_service import METADATA_KEY

STEPS = [{"id": name, "title": name, "text": name} for name in ("a", "b", "c")]


def spec(context="example_project", **step):
    return parse_walkthrough({"id": "x.tour", "title": "Tour", "context": context, "steps": [{**STEPS[0], **step}, *STEPS[1:]]})


@pytest.fixture
def project(tmp_path):
    path = example.make_project(tmp_path / "one")
    manager = ProjectManager()
    assert manager.load_project(str(path))
    yield SimpleNamespace(pm=manager, path=path)
    if manager._conn is not None:
        example.close(manager)


def store_for(manager, is_open=lambda: True):
    store = ProgressStore.__new__(ProgressStore)        # its own settings are not used here
    store.in_project = ProjectProgress(manager, is_open)
    return store


def test_two_copies_keep_separate_places(project, tmp_path):
    session = WalkthroughSession(spec(), store_for(project.pm))
    session.next()
    session.set_checked("tick", True)
    first, second = project.path, tmp_path / "one" / "second.pdfproj"
    example.close(project.pm)
    shutil.copyfile(first, second)
    before = first.read_bytes()

    assert project.pm.load_project(str(second))
    session.reload()
    session.next()
    assert session.step.id == "c"
    session.reset()
    assert session.step.id == "a" and not session.progress.done
    example.close(project.pm)
    assert first.read_bytes() == before                 # resetting one copy never writes to another

    assert project.pm.load_project(str(first))
    session.reload()
    assert (session.step.id, session.progress.done, session.progress.checked) == ("b", {"a"}, {"b.tick"})


def test_other_walkthroughs_stay_on_the_computer_and_nothing_is_saved_without_a_copy(project):
    store = store_for(project.pm, is_open=lambda: False)
    assert store.place_for(spec("any_project")) is store
    session = WalkthroughSession(spec(), store)
    session.next()
    assert session.step.id == "b" and not project.pm.get_metadata(KEY, "")


@pytest.mark.parametrize("saved", ["not json", "[]", '{"x.tour": 5}', '{"x.tour": {"step_id": "gone", "done": ["a", "old"]}}'])
def test_damaged_or_older_progress_still_opens(project, saved):
    project.pm.set_metadata(KEY, saved)
    progress = store_for(project.pm).in_project.load_walkthrough(spec())
    assert progress.done <= {"a"} and progress.step_id in ("", "b")


@pytest.fixture
def watch(project, monkeypatch, qapp_):
    monkeypatch.setattr(completion_watcher, "POLL_MS", 100000)      # looked at by hand
    targets = UITargetRegistry()
    walkthrough_counts.install_counts(targets, project.pm, lambda: None)
    done = []

    def start(kind, name):
        watcher = completion_watcher.CompletionWatcher(targets, None)
        watcher.done.connect(lambda: done.append(name))
        watcher.arm(DoneWhen((DoneRoute(kind, name),)))
        return watcher
    return SimpleNamespace(start=start, done=done, run=lambda sql, *args: (project.pm._conn.execute(sql, args), project.pm._conn.commit()))


@pytest.fixture(scope="module")
def qapp_():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_only_a_changed_note_counts_as_editing_one(watch):
    watch.run("UPDATE highlights SET note_content = 'first thought' WHERE id = 'high-1'")
    watcher = watch.start("changed", "note.texts")
    watch.run("INSERT INTO highlights (id, doc_id, page_num, rect_coords, note_content) VALUES ('new', 'x', 0, '[]', 'another')")
    watch.run("UPDATE highlights SET note_content = '' WHERE id = 'high-1'")
    watcher._look()
    assert not watch.done                               # a new note, or an emptied one, is not an improved one
    watch.run("UPDATE highlights SET note_content = 'better thought' WHERE id = 'high-1'")
    watcher._look()
    assert watch.done == ["note.texts"]


def test_writing_in_the_scratchpad_counts_and_opening_it_does_not(watch, project):
    pad = {"id": "p", "text": "Question", "revision": 1}
    project.pm.set_metadata(METADATA_KEY, json.dumps({"pads": [pad]}))
    watcher = watch.start("changed", "scratchpad.text")
    project.pm.set_metadata(METADATA_KEY, json.dumps({"pads": [{**pad, "revision": 2}]}))
    watcher._look()
    assert not watch.done
    project.pm.set_metadata(METADATA_KEY, json.dumps({"pads": [{**pad, "text": "Question\nA doubt"}]}))
    watcher._look()
    assert watch.done == ["scratchpad.text"]


def test_evidence_counts_documents_not_quotes(watch):
    def quote(name, source):
        watch.run("INSERT INTO entities (id, entity_type, properties) VALUES (?, 'entity.evidence', ?)", name,
                  json.dumps({"canonical_source_id": source}))
        watch.run("INSERT INTO relations (id, source_id, target_id, relation_type, properties) "
                  "VALUES (?, ?, 'card-claim', 'relation.supports', '{}')", f"r-{name}", name)
    quote("q1", "source:one")
    watcher = watch.start("more", "project.evidence_sources")
    quote("q2", "source:one")
    watcher._look()
    assert not watch.done
    quote("q3", "source:two")
    watcher._look()
    assert watch.done == ["project.evidence_sources"]


def test_deleting_or_renaming_texts_never_fails():
    assert not changed(Texts("a", {"x": 1}), Texts("a", {})) and changed(Texts("a", {"x": 1}), Texts("a", {"x": 2, "y": 3}))


@pytest.mark.parametrize("step, message", [
    ({"needs": "ai.chat"}, "needs must be a list"), ({"hints": [""]}, "hints must be a list"),
    ({"internet": "yes"}, "internet must be"), ({"done_when": {"changed": "project.claims"}}, "unknown text")])
def test_new_fields_are_checked(step, message):
    data = {"id": "x.y", "title": "T", "steps": [{**STEPS[0], **step}]}
    assert any(message in error for error in validate_walkthrough_data(data))


def test_needs_none_and_empty_differ():
    assert spec().steps[0].needs is None and spec(needs=[]).steps[0].needs == []
