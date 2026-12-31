"""Opening, resuming and resetting through the real project service."""
import os
import shutil
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

import example_project_helpers as example
from core.events.event_bus import EventBus
from core.project_manager import ProjectManager
from core.services.example_project import service as module
from core.services.example_project.service import ExampleProjectService
from core.services.project.project_app_service import ProjectAppService


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def bundle_dir(tmp_path_factory):
    return example.make_bundle(tmp_path_factory.mktemp("example"))


@pytest.fixture
def app(qapp, bundle_dir, tmp_path, monkeypatch):
    notices = []
    monkeypatch.setattr(module, "notify", lambda text, *args, **options: notices.append((text, options)))
    manager = ProjectManager()
    projects = ProjectAppService(manager, None)
    llm = SimpleNamespace(_embedding_model_name=lambda: example.MODEL)
    service = ExampleProjectService(manager, EventBus.get_instance(), str(tmp_path), llm, folder=bundle_dir)
    yield SimpleNamespace(pm=manager, projects=projects, service=service, notices=notices, llm=llm)
    service.shutdown()
    bus = EventBus.get_instance()
    bus.project_action_requested.disconnect(projects._handle_intent)
    bus.project_loaded.disconnect(service._project_opened)
    bus.project_clearing_started.disconnect(service._project_closing)
    projects.lock.release()
    if manager._conn is not None:
        example.close(manager)


def wait(condition, seconds=15):
    loop, ticks = QEventLoop(), QTimer()
    ticks.timeout.connect(lambda: condition() and loop.quit())
    ticks.start(10)
    QTimer.singleShot(seconds * 1000, loop.quit)
    if not condition():
        loop.exec()
    assert condition()


def test_first_open_makes_a_copy_and_the_next_resumes_it(app):
    done = []
    app.service.open(lambda: done.append("tutorial"))
    assert app.service.busy
    wait(app.service.is_open)
    assert done == ["tutorial"] and not app.service.busy
    first = app.pm.project_filepath
    assert len(app.pm.list_source_entities()) == len(app.pm.list_sources()) == 2
    assert all(os.path.isfile(source["path"]) for source in app.pm.list_sources())
    app.pm.set_metadata("note", "mine")
    app.projects._create_project(str(app.service.root.parent / "other.pdfproj"))
    assert not app.service.is_open()
    app.service.open()
    assert app.pm.project_filepath == first and app.pm.get_metadata("note") == "mine"


def test_results_are_said_to_be_prepared_and_nothing_is_processed(app):
    app.service.open()
    wait(app.service.is_open)
    texts = [text for text, _options in app.notices]
    assert any("prepared in advance" in text for text in texts)
    assert app.pm._conn.execute("SELECT COUNT(*) FROM intelligence_jobs").fetchone()[0] == 0


def test_reset_opens_a_fresh_copy_and_keeps_the_users_work(app):
    app.service.open()
    wait(app.service.is_open)
    old = app.pm.project_filepath
    app.pm.set_metadata("note", "mine")
    app.service.reset()
    wait(lambda: not os.path.exists(old))
    assert app.service.is_open() and app.pm.project_filepath != old and not app.pm.get_metadata("note")
    kept = next(folder for folder in app.service.root.iterdir() if " - kept " in folder.name)
    from core.services.example_project import files
    with files.closed_project(kept / os.path.basename(old)) as conn:
        assert files.metadata(conn, "note") == "mine"
    wait(lambda: any(str(kept) in text for text, _options in app.notices))


def test_failed_reset_leaves_the_old_copy_open(app, monkeypatch):
    app.service.open()
    wait(app.service.is_open)
    old = app.pm.project_filepath
    monkeypatch.setattr(module.working_copy, "make_copy", lambda *_a: (_ for _ in ()).throw(module.ExampleError("The disk is full.")))
    app.service.reset()
    wait(lambda: any("disk is full" in text for text, _options in app.notices))
    assert app.pm.project_filepath == old and os.path.exists(old) and not app.service.busy


def test_named_objects_answer_only_while_the_example_is_open(app):
    assert app.service.find("main-claim") is None
    app.service.open()
    wait(app.service.is_open)
    assert app.service.find("main-claim").place["board"] == "1"
    assert app.service.find("first-note").place["page"] == 0
    assert app.service.find("nobody") is None and app.service.label("main-claim") == "the main claim"


def test_another_embedding_model_is_explained(app):
    assert app.service.search_note() == ""
    app.llm._embedding_model_name = lambda: "mxbai-embed-large"
    assert "indexed with nomic-embed-text" in app.service.search_note()
    app.service.capability_service = SimpleNamespace(available=lambda _name: False)
    assert "need an embedding model" in app.service.search_note()


def test_without_an_example_nothing_happens(qapp, tmp_path):
    service = ExampleProjectService(ProjectManager(), EventBus.get_instance(), str(tmp_path), folder=tmp_path / "none")
    assert not service.available and "not included" in service.unavailable
    service.open()
    assert not service.busy and service.last_copy() is None


def _contents(folder):
    return {path.relative_to(folder): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


def test_starting_over_and_going_back_leaves_every_other_copy_as_it_was(app):
    app.service.open()
    wait(app.service.is_open)
    from core.services.project.source_relink_service import SourceRelinkService
    links = SourceRelinkService(app.pm, EventBus.get_instance())    # as in the program: a kept copy has another folder name
    first = app.service.open_copy()
    app.pm.set_metadata("note", "first")
    app.service.open_new()
    wait(lambda: app.service.is_open() and app.service.open_copy() != first and not app.service.busy)
    second, before = app.service.open_copy(), _contents(first.parent)
    app.pm.set_metadata("note", "second")
    app.service.reset()
    wait(lambda: not second.exists())
    assert _contents(first.parent) == before                    # nothing in the first copy was touched
    assert len(app.service.copies()) == 3
    kept = next(copy for copy in app.service.copies() if " - kept " in copy.parent.name)
    for copy, note in ((first, "first"), (kept, "second")):
        app.service.open_this(copy)
        assert app.service.open_copy() == copy and app.pm.get_metadata("note") == note
        wait(lambda: all(os.path.isfile(source["path"]) for source in app.pm.list_sources()))
    links.shutdown()


def test_a_newer_example_leaves_older_copies_alone(app, bundle_dir, tmp_path):
    app.service.open()
    wait(app.service.is_open)
    old = app.service.open_copy()
    app.pm.set_metadata("note", "mine")
    newer = tmp_path / "newer"
    shutil.copytree(bundle_dir, newer)
    example.edit_json(newer / "manifest.json", version="2")
    app.service.bundle = module.read_bundle(newer)
    app.projects._create_project(str(tmp_path / "other.pdfproj"))
    app.service.open()
    assert app.service.open_copy() == old and app.pm.get_metadata("note") == "mine"
    app.service.open_new()
    wait(lambda: app.service.is_open() and app.service.open_copy() != old and not app.service.busy)
    from core.services.example_project import files
    assert files.read_mark(app.pm.get_metadata("example_project"))["version"] == "2" and old.exists()


@pytest.mark.skipif(sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs folder permissions")
def test_a_program_folder_nobody_may_write_to_is_enough(app, bundle_dir):
    try:
        for path in bundle_dir.iterdir():
            path.chmod(0o444)
        bundle_dir.chmod(0o555)
        app.service.open()
        wait(app.service.is_open)
        app.pm.set_metadata("note", "mine")
        assert app.pm.get_metadata("note") == "mine" and os.access(app.service.open_copy(), os.W_OK)
    finally:
        bundle_dir.chmod(0o755)
        for path in bundle_dir.iterdir():
            path.chmod(0o644)


def test_without_its_index_a_copy_still_opens_with_everything_else(app):
    app.service.open()
    wait(app.service.is_open)
    copy = app.service.open_copy()
    app.projects._create_project(str(app.service.root.parent / "other.pdfproj"))
    shutil.rmtree(f"{copy}_chroma_db")
    app.service.open_this(copy)
    assert app.service.is_open() and app.service.find("main-claim") and app.service.find("a-passage")
