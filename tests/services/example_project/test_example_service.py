"""Opening, resuming and resetting through the real project service."""
import os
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
