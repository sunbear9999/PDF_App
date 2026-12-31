"""The Welcome Center, its start-up choice, and the button that shows a thing of the example project."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from core.events.domains.help_events import HelpIntent
from core.help.walkthrough_loader import EXAMPLE_ID, RESEARCH_ID, WALKTHROUGHS_DIR
from core.help.walkthrough_models import DRAFT
from core.help.walkthrough_registry import DRAFTS_ENV, WalkthroughRegistry
from core.services.example_project.objects import ProjectObject
from gui.components.dialogs.general_settings_tab import GeneralSettingsTab
from gui.help import example_objects, welcome_center
from gui.help.welcome_center import WelcomeCenter, shows_at_startup

APP = QApplication.instance() or QApplication([])


class Bus(QObject):
    help_action_requested = Signal(object, object)
    theme_changed = Signal(object, object)
    document_action_requested = Signal(object, object)


class Example(QObject):
    changed = Signal()

    def __init__(self, available=True):
        super().__init__()
        self.available, self.busy, self.copy, self.opened, self.calls = available, False, None, False, []
        self.kept = []
        self.bundle = SimpleNamespace(summary="About lakes.")

    def is_open(self): return self.opened
    def last_copy(self): return self.copy
    def copies(self): return self.kept
    def open_this(self, copy): self.calls.append(copy)
    def open(self, then=None): self.calls.append("open"); then and then()
    def open_new(self): self.calls.append("new")
    def reset(self): self.calls.append("reset")


@pytest.fixture
def desk(monkeypatch):
    settings = QSettings("PDFMultitool", "Workspace")
    settings.remove(welcome_center.STARTUP_KEY)
    settings.remove(welcome_center.OLD_KEY)
    asked, bus, shown = [], Bus(), []
    bus.help_action_requested.connect(lambda intent, payload: asked.append((intent, payload)))
    tutorials = {EXAMPLE_ID}
    help_service = SimpleNamespace(walkthroughs=SimpleNamespace(get=lambda key: key in tutorials or None))

    def make(example):
        window = WelcomeCenter(SimpleNamespace(bus=bus, example_project_service=example, help_service=help_service))
        window.show()
        shown.append(window)
        return window
    yield SimpleNamespace(make=make, asked=asked, bus=bus, tutorials=tutorials)
    for window in shown:
        window.close()


def test_all_starting_points_are_there_and_none_blocks(desk):
    window = desk.make(Example())
    assert not window.isModal()
    for button in (window.explore, window.tutorial, window.research, window.browse, window.ai_setup, window.help, window.go_on):
        assert button.isVisible() and button.isEnabled()
    assert "About lakes." in window.example_text.text()


@pytest.mark.parametrize("button, intent, expected", [
    ("research", HelpIntent.SHOW_WALKTHROUGH, RESEARCH_ID), ("browse", HelpIntent.SHOW_WALKTHROUGH, ""),
    ("help", HelpIntent.SHOW_CENTER, ""), ("tutorial", HelpIntent.START_TUTORIAL, EXAMPLE_ID)])
def test_each_choice_asks_for_its_place(desk, button, intent, expected):
    getattr(desk.make(Example()), button).click()
    assert desk.asked[-1][0] == intent and desk.asked[-1][1].tutorial_id == expected


@pytest.mark.parametrize("example", [None, Example(available=False)])
def test_without_an_example_it_says_so_and_offers_nothing(desk, example):
    window = desk.make(example)
    assert "not included" in window.example_text.text()
    assert not any(b.isVisible() for b in (window.explore, window.tutorial, window.fresh, window.start_over))


def test_unwritten_tutorial_is_not_offered(desk):
    desk.tutorials.clear()
    window = desk.make(Example())
    assert window.explore.isVisible() and not window.tutorial.isVisible()


def test_with_a_copy_it_continues_and_start_over_asks_first(desk, monkeypatch):
    example = Example()
    example.copy = "somewhere"
    window = desk.make(example)
    assert "Continue" in window.explore.text() and window.fresh.isVisible()
    answers = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: next(answers))
    window.start_over.click()
    assert example.calls == []
    window.start_over.click()
    assert example.calls == ["reset"]


def test_buttons_wait_while_a_copy_is_made(desk):
    example = Example()
    window = desk.make(example)
    example.busy = True
    example.changed.emit()
    assert not window.explore.isEnabled() and "Preparing" in window.example_text.text()


def test_startup_choice_is_kept_and_shared_with_settings(desk):
    assert shows_at_startup()
    desk.make(Example()).at_startup.setChecked(False)
    assert not shows_at_startup()
    tab = GeneralSettingsTab(SimpleNamespace(bus=desk.bus))
    assert not tab.welcome.isChecked()
    tab.welcome.setChecked(True)
    assert shows_at_startup()


def test_an_earlier_no_to_the_help_window_still_counts(desk):
    QSettings("PDFMultitool", "Workspace").setValue(welcome_center.OLD_KEY, False)
    assert not shows_at_startup()


def test_it_fits_a_small_screen(desk):
    window = desk.make(Example())
    window.resize(900, 440)
    APP.processEvents()
    assert window.height() == 440 and window.go_on.geometry().bottom() < 440


def test_drafts_are_never_offered(monkeypatch):
    monkeypatch.delenv(DRAFTS_ENV, raising=False)
    registry = WalkthroughRegistry()
    registry.example_included = lambda: True
    registry.load_folder(WALKTHROUGHS_DIR)
    assert not registry.problems
    for spec in registry.listed():
        assert spec.status != DRAFT and all(step.status != DRAFT and "TO WRITE" not in step.body for step in spec.steps)
    everything = {spec.id: spec for spec in registry.all()}
    assert EXAMPLE_ID in everything and (everything[EXAMPLE_ID].status != DRAFT or registry.get(EXAMPLE_ID) is None)
    stages = [step.id for step in everything[RESEARCH_ID].steps]
    assert stages.index("choose_setup") < stages.index("search_terms")      # setup comes before anything that uses AI


def test_example_walkthrough_needs_an_included_example():
    registry = WalkthroughRegistry()
    registry.register_data({"id": "a.b", "title": "T", "context": "example_project",
                            "steps": [{"id": "s", "title": "S", "text": "x", "object": "claim"}]})
    assert registry.get("a.b") is None
    registry.example_included = lambda: True
    assert registry.get("a.b").steps[0].object == "claim"
    assert not registry.register_data({"id": "a.c", "title": "T", "steps": [{"id": "s", "title": "S", "text": "x", "object": "claim"}]})


def test_showing_an_object(desk, monkeypatch):
    opened, said, parent = [], [], QWidget()
    desk.bus.document_action_requested.connect(lambda _intent, payload: opened.append(payload.path))
    objects = {"paper": ProjectObject("document", "s1", "Paper", {"path": "/x.pdf", "source_id": "s1"})}
    service = SimpleNamespace(is_open=lambda: True, find=objects.get)
    context = SimpleNamespace(bus=desk.bus, example_project_service=service)
    assert example_objects.show_object(context, "paper", parent, said.append) and opened == ["/x.pdf"]
    assert not example_objects.show_object(context, "gone", parent, said.append) and "no longer" in said[-1]
    service.is_open = lambda: False
    assert not example_objects.show_object(context, "paper", parent, said.append) and "Open the example" in said[-1]


def test_another_copy_can_be_chosen_once_there_are_two(desk, tmp_path):
    example = Example()
    first, second = tmp_path / "Example" / "p.pdfproj", tmp_path / "Example & more" / "p.pdfproj"
    for path in (first, second):
        path.parent.mkdir()
        path.write_bytes(b"")
    example.open_copy = lambda: first
    example.kept = [first]
    window = desk.make(example)
    assert not window.others.isVisible()
    example.kept = [first, second]
    example.changed.emit()
    assert window.others.isVisible()
    window.others.click()
    here, other = window.copies_menu.actions()
    assert not here.isEnabled() and other.isEnabled() and other.text().startswith("Example && more")
    other.trigger()
    assert example.calls == [second] and not window.isVisible()
