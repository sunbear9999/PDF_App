"""Tutorials show the user how instead of acting: guided open-dock steps, click/type advance."""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget

from core.help import step_watchers
from core.help.models import TutorialState, TutorialStep
from core.help.tutorial_engine import TutorialEngine
from core.help.ui_target_registry import UITargetRegistry

APP = QApplication.instance() or QApplication([])


class Bus(QObject):
    help_action_requested = Signal(object, object)
    status_message_requested = Signal(str, int)


class Executor:
    def __init__(self):
        self.ran = []

    def execute_many(self, actions):
        self.ran.extend(actions)


def _engine(monkeypatch, provider=True):
    monkeypatch.setattr(step_watchers, "CLICK_SETTLE_MS", 1)
    monkeypatch.setattr(step_watchers, "TYPE_PAUSE_MS", 1)
    monkeypatch.setattr(step_watchers, "CONDITION_POLL_MS", 5)
    registry, executor = UITargetRegistry(), Executor()
    window = QWidget()
    opener = QPushButton("Research Assistant", window)
    field = QLineEdit(window)
    state = {"open": False}
    registry.register_widget("toolbar.research_btn", opener)
    registry.register_widget("search.manual_input", field)
    registry.register_condition("dock_open.research", lambda: state["open"])
    if provider:
        registry.set_guide_provider(lambda action: {
            "target_id": "toolbar.research_btn", "done": "dock_open.research",
            "text": "Click **Research Assistant** in the toolbar to open it."}
            if action.get("type") == "open_dock" else None)
    engine = TutorialEngine(None, registry, executor, Bus())
    shown = []
    engine.step_ready.connect(lambda step, target: shown.append((step.id, target)))
    window.show()
    return engine, executor, state, opener, field, shown, window


def _wait(predicate, ms=1000):
    for _ in range(ms // 5):
        if predicate():
            return True
        QTest.qWait(5)
    return predicate()


def test_opening_a_dock_is_shown_not_done_and_continues_when_the_user_opens_it(monkeypatch):
    engine, executor, state, opener, field, shown, _w = _engine(monkeypatch)
    step = TutorialStep(id="terms", target_id="search.manual_input", text="Type your search terms here",
                        before_actions=[{"type": "open_dock", "dock_id": "research"}], advance_condition="type")
    assert engine.start_single_step(step)
    assert shown[0] == ("terms.guide0", opener) and executor.ran == []       # nothing opened for the user
    assert not engine.is_single_step and engine.step_count == 2
    state["open"] = True                                                      # the user clicked the button
    assert _wait(lambda: len(shown) == 2) and shown[1] == ("terms", field)
    done = []
    engine.last_step_done.connect(lambda: done.append(True))
    field.textEdited.emit("library AND immigration")                          # the user typed
    assert _wait(lambda: done) and engine.current_step.id == "terms"          # the last text waits to be read
    engine.advance()                                                          # Finish
    assert engine.current_step is None


def test_the_last_text_stays_on_screen_until_finish(monkeypatch):
    from PySide6.QtWidgets import QMainWindow
    from gui.help.tutorial_overlay import AUTO_HINT, DONE_NOTE, TutorialOverlay
    engine, _x, state, _o, _f, _shown, _w = _engine(monkeypatch)
    window = QMainWindow()
    window.show()
    overlay = TutorialOverlay(window, engine, {})
    card = overlay._card
    engine.start_single_step(TutorialStep(id="use", target_id="toolbar.research_btn", text="Here you search",
                                          before_actions=[{"type": "open_dock", "dock_id": "research"}]))
    engine.note_done()                                                        # noticed while still on the way
    assert AUTO_HINT in card._step_label.text() and DONE_NOTE not in card._step_label.text()
    state["open"] = True
    assert _wait(lambda: "Here you search" in card._step_label.text())
    QTest.qWait(50)
    assert card.isVisible() and overlay.isVisible() and card._next_btn.text() == "Finish"
    engine.note_done()
    assert card.isVisible() and not overlay.isVisible() and DONE_NOTE in card._step_label.text()
    card._next_btn.click()
    assert not card.isVisible() and engine.current_step is None
    window.close()


def test_a_dock_already_open_skips_its_guide_and_click_steps_advance_on_click(monkeypatch):
    engine, executor, state, opener, _field, shown, _w = _engine(monkeypatch)
    state["open"] = True
    first = TutorialStep(id="press", target_id="toolbar.research_btn", text="Press it",
                         before_actions=[{"type": "open_dock", "dock_id": "research"}], advance_condition="click")
    second = TutorialStep(id="then", target_id="search.manual_input", text="Then type")
    assert engine.start_steps([first, second])
    assert [s for s, _ in shown] == ["press"]
    QTest.mouseClick(opener, Qt.MouseButton.LeftButton)
    assert _wait(lambda: [s for s, _ in shown] == ["press", "then"])
    engine.go_back()                                                          # back lands on the real step
    assert shown[-1][0] == "press"
    engine.cancel()


def test_without_a_guide_the_old_action_still_runs(monkeypatch):
    engine, executor, _state, _o, _f, shown, _w = _engine(monkeypatch, provider=False)
    step = TutorialStep(id="x", target_id="search.manual_input", text="Here",
                        before_actions=[{"type": "open_dock", "dock_id": "plugin_dock"}])
    assert engine.start_single_step(step) and engine.is_single_step
    assert executor.ran == [{"type": "open_dock", "dock_id": "plugin_dock"}]
    engine.cancel()


def test_guidance_targets_describe_toolbar_and_menu_openers_and_tabs():
    from types import SimpleNamespace
    from gui.help.guidance_targets import install_guidance
    registry = UITargetRegistry()
    dm = SimpleNamespace(registry={"notes": SimpleNamespace(menu_name="Notes List"),
                                   "research": SimpleNamespace(menu_name="Research Assistant"),
                                   "intelligence": SimpleNamespace(menu_name="Intelligence")},
                         get_inner_widgets=lambda _d: [], get_instances=lambda _d: [])
    spec = SimpleNamespace(id="reading_list", label="Reading list", icon="books")
    core = SimpleNamespace(intelligence_view_registry=SimpleNamespace(get=lambda v: spec if v == "reading_list" else None))
    install_guidance(registry, SimpleNamespace(dock_manager=dm), SimpleNamespace(core=core))
    research = registry.guide_for({"type": "open_dock", "dock_id": "research"})
    assert research["target_id"] == "toolbar.research_btn" and "Research Assistant" in research["text"]
    intel = registry.guide_for({"type": "open_dock", "dock_id": "intelligence"})
    assert intel["target_id"] == "toolbar.intelligence_btn" and "**Intelligence**" in intel["text"]
    notes = registry.guide_for({"type": "open_dock", "dock_id": "notes"})
    assert notes["target_id"] == "toolbar.other_tools_btn" and "Notes List" in notes["text"]
    tab = registry.guide_for({"type": "select_tab", "dock_id": "research", "tab_index": 3})
    assert tab["target_id"] == "research.tab_button.3" and "Search" in tab["text"]
    view = registry.guide_for({"type": "select_tab", "dock_id": "intelligence", "view_id": "reading_list"})
    assert view["done"] == "intel_view.reading_list" and "Reading list" in view["text"]
    assert registry.guide_for({"type": "open_dock", "dock_id": "unknown"}) is None
    assert not registry.is_met("dock_open.research")


def test_a_dock_behind_another_tab_is_not_open_and_is_guided_to_its_tab():
    """The Intelligence dock tabbed behind the walkthrough: tell the user to click its tab first."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QDockWidget, QLabel, QMainWindow, QTabBar
    from gui.help.guidance_targets import install_guidance
    window = QMainWindow()
    window.setCentralWidget(QLabel("centre"))
    walk, intel = QDockWidget("Walkthrough", window), QDockWidget("Intelligence", window)
    for dock in (walk, intel):
        dock.setWidget(QLabel(dock.windowTitle()))
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    window.tabifyDockWidget(walk, intel)
    window.resize(800, 600)
    window.show()
    walk.raise_()
    QTest.qWait(50)
    dm = SimpleNamespace(registry={"intelligence": SimpleNamespace(menu_name="Intelligence")},
                         get_inner_widgets=lambda d: [intel.widget()] if d == "intelligence" else [],
                         get_instances=lambda d: [intel] if d == "intelligence" else [])
    registry = UITargetRegistry()
    install_guidance(registry, _Proxy(window, dm), SimpleNamespace(core=None))
    guide = registry.guide_for({"type": "open_dock", "dock_id": "intelligence"})
    assert guide["target_id"] == "dock_tab.intelligence" and "Intelligence" in guide["text"]
    assert isinstance(registry.resolve("dock_tab.intelligence"), QTabBar)
    assert not registry.is_met("dock_open.intelligence")                  # hidden behind the walkthrough
    intel.raise_()
    assert _wait(lambda: registry.is_met("dock_open.intelligence"))
    window.close()


class _Proxy:
    """A main window stand-in: the real QMainWindow plus a dock manager."""

    def __init__(self, window, dm):
        self._window, self.dock_manager = window, dm

    def __getattr__(self, name):
        return getattr(self._window, name)


def test_the_engine_waits_for_a_target_hidden_behind_a_tab(monkeypatch):
    engine, _executor, _state, _opener, field, shown, window = _engine(monkeypatch)
    field.hide()
    assert engine.start_steps([TutorialStep(id="t", target_id="search.manual_input", text="Type")])
    assert shown == []                                                        # nothing spotlighted yet
    field.show()
    assert _wait(lambda: shown and shown[0][0] == "t", ms=2000)
    engine.cancel()
