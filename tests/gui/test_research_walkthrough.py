"""GUI tests for the Guided Research Walkthrough dock, AI-off handling, and spotlight fallback."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QMainWindow, QPushButton, QStackedWidget, QWidget,
)

from core.events.domains.help_events import HelpIntent, HelpPayload
from core.help.action_executor import ApprovedActionExecutor
from core.help.progress_store import ProgressStore
from core.help.tutorial_engine import TutorialEngine
from core.help.tutorial_registry import TutorialRegistry
from core.help.ui_target_registry import UITargetRegistry
from core.help.walkthrough_loader import load_research_walkthrough
from core.help.walkthrough_registry import WalkthroughRegistry
from gui.help.help_gui_coordinator import HelpGUICoordinator
from gui.help.walkthrough_player import WalkthroughPlayer
from tests import capability_helpers as setups
from tests.capability_helpers import capability_service, install


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    if existing is not None:
        pytest.skip("a non-GUI QCoreApplication is already installed")
    return QApplication([])


@pytest.fixture
def toplevel_watch(monkeypatch):
    shown = []
    original = QWidget.setVisible

    def patched(self, visible):
        if visible and self.isWindow() and self.parent() is None and not isinstance(self, QMainWindow):
            shown.append(type(self).__name__)
        return original(self, visible)

    monkeypatch.setattr(QWidget, "setVisible", patched)
    return shown


class _FakeBus(QObject):
    help_action_requested = Signal(object, object)
    help_event_occurred = Signal(object, object)
    status_message_requested = Signal(str, int)
    ai_availability_changed = Signal(bool)
    theme_changed = Signal(object, object)


def _make_ctx(tmp_path, monkeypatch, ai_enabled=True):
    settings_file = str(tmp_path / "settings.ini")
    original_init = ProgressStore.__init__

    def fake_init(self):
        self._settings = QSettings(settings_file, QSettings.Format.IniFormat)

    monkeypatch.setattr(ProgressStore, "__init__", fake_init)
    bus = _FakeBus()
    targets = UITargetRegistry()
    tut_reg = TutorialRegistry()
    executor = ApprovedActionExecutor(targets, bus)
    engine = TutorialEngine(tut_reg, targets, executor, bus)
    store = ProgressStore()
    spec = load_research_walkthrough()
    hs = SimpleNamespace(
        ui_target_registry=targets,
        tutorial_registry=tut_reg,
        help_registry=None,
        progress_store=store,
        tutorial_engine=engine,
        walkthrough_spec=spec,
        walkthroughs=WalkthroughRegistry(tut_reg),
    )
    llm = SimpleNamespace(ai_enabled=ai_enabled)
    ctx = SimpleNamespace(help_service=hs, bus=bus, llm_manager=llm, keybinding_registry=None,
                          capability_service=capability_service(setups.CHAT_ONLY if ai_enabled else setups.NONE))
    return ctx, hs, bus, original_init


def _wait(pred, timeout=6.0):
    end = time.monotonic() + timeout
    while not pred() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return pred()


def test_panel_no_stray_windows_and_persists_progress(app, toplevel_watch, tmp_path, monkeypatch):
    ctx, hs, _bus, _ = _make_ctx(tmp_path, monkeypatch, ai_enabled=True)
    win = QMainWindow()
    panel = WalkthroughPlayer(ctx, ctx.help_service.walkthrough_spec, win)
    win.setCentralWidget(panel)
    win.show()
    QApplication.processEvents()
    assert toplevel_watch == []

    # Advance to step 2 and tick a checklist item
    panel.go_next()
    panel.go_next()
    assert panel.current_step_index == 2
    assert panel._check_boxes
    key = panel.current_step.checklist[0].id
    panel._check_boxes[0].setChecked(True)
    QApplication.processEvents()

    # Fresh instance restores step + tick
    panel2 = WalkthroughPlayer(ctx, ctx.help_service.walkthrough_spec, win)
    assert panel2.current_step_index == 2
    assert panel2.session.is_checked(key) and panel2.session.done_count == 2

    # Reset clears state cleanly
    panel2.reset_progress()
    assert panel2.current_step_index == 0
    assert not panel2.session.progress.checked and not panel2.session.progress.done
    win.close()


def test_ai_off_shows_fallback_note_without_hiding_step(app, tmp_path, monkeypatch):
    ctx, _hs, bus, _ = _make_ctx(tmp_path, monkeypatch, ai_enabled=False)
    win = QMainWindow()
    panel = WalkthroughPlayer(ctx, ctx.help_service.walkthrough_spec, win)
    win.setCentralWidget(panel)
    win.show()

    # Jump to Search Terms step (has ai_off_note + manual & AI hooks)
    search_idx = next(i for i, s in enumerate(panel._spec.steps) if s.id == "search_terms")
    panel.go_to_step(search_idx)
    QApplication.processEvents()
    assert panel.view.ai_badge.isVisible()
    assert panel.view.ai_off_box.isVisible()
    assert panel.view.hooks_bar.isVisible()
    hook_states = {b.text(): b.isEnabled() for b in panel.view.hooks_bar.buttons}
    assert hook_states["Show me: Write my own terms"] is True
    assert hook_states["Show me: Generate terms with AI"] is False
    assert hook_states["Show me: Query count slider"] is False

    # Turning AI on hides the AI-off note and enables AI hooks live
    install(ctx.capability_service, setups.CHAT_ONLY)
    QApplication.processEvents()
    assert not panel.view.ai_badge.isVisible()
    assert not panel.view.ai_off_box.isVisible()
    hook_states = {b.text(): b.isEnabled() for b in panel.view.hooks_bar.buttons}
    assert hook_states["Show me: Generate terms with AI"] is True
    assert hook_states["Show me: Query count slider"] is True
    win.close()


def test_missing_anchor_shows_inline_fallback(app, tmp_path, monkeypatch):
    ctx, hs, _bus, _ = _make_ctx(tmp_path, monkeypatch, ai_enabled=True)
    win = QMainWindow()
    panel = WalkthroughPlayer(ctx, ctx.help_service.walkthrough_spec, win)
    win.setCentralWidget(panel)
    win.show()

    # Go to a step with an anchor that is NOT registered
    idx = next(i for i, s in enumerate(panel._spec.steps) if s.target_id)
    panel.go_to_step(idx)
    monkeypatch.setattr("core.help.tutorial_engine._POLL_INTERVAL_MS", 10)
    monkeypatch.setattr("core.help.tutorial_engine._POLL_TIMEOUT_MS", 30)
    panel.show_where()
    assert _wait(lambda: panel.view.status.isVisible(), timeout=1.0)
    assert panel.view.status.text()
    win.close()


def test_coordinator_select_tab_supports_research_and_intelligence(app, tmp_path, monkeypatch):
    ctx, _hs, bus, _ = _make_ctx(tmp_path, monkeypatch, ai_enabled=True)

    # Fake Research dock (stacked_widget + nav_group)
    research = QWidget()
    research.nav_group = QButtonGroup(research)
    research.stacked_widget = QStackedWidget(research)
    for i in range(4):
        btn = QPushButton(str(i), research)
        btn.setCheckable(True)
        research.nav_group.addButton(btn, i)
        research.stacked_widget.addWidget(QWidget())

    # Fake Intelligence dock (show_view)
    shown_views = []
    intel = QWidget()
    intel.show_view = lambda vid: shown_views.append(vid) or True

    class _FakeDM:
        def get_inner_widgets(self, dock_id):
            return {"research": [research], "intelligence": [intel]}.get(dock_id, [])

        def spawn(self, _dock_id):
            return None

    win = QMainWindow()
    win.dock_manager = _FakeDM()
    coord = HelpGUICoordinator(win, ctx, parent=win)
    bus.help_action_requested.emit(
        HelpIntent.SELECT_TAB, HelpPayload(dock_id="research", tab_index=3)
    )
    bus.help_action_requested.emit(
        HelpIntent.SELECT_TAB, HelpPayload(dock_id="intelligence", view_id="reading_list")
    )
    QApplication.processEvents()
    assert research.stacked_widget.currentIndex() == 3
    assert research.nav_group.button(3).isChecked()
    assert shown_views == ["reading_list"]
    coord.shutdown()
    win.close()


def test_tutorial_card_single_step_mode_and_ai_off_search_gate(app, tmp_path, monkeypatch):
    from core.help.models import TutorialStep
    from gui.help.tutorial_overlay import TutorialCard
    from gui.docks.unified_research.unified_dock import UnifiedResearchDock

    win = QMainWindow()
    card = TutorialCard({}, parent=win)
    step = TutorialStep(id="s1", target_id="dock.intelligence", text="Look here")
    card.update_step(step, 0, 1, single_step=True)
    assert card._next_btn.text() == "Finish"
    assert not card._back_btn.isVisible()
    assert not card._skip_btn.isVisible()
    assert not card._exit_btn.isVisible()

    # Every tab opens without a model; one that this version leaves out does not.
    dock = SimpleNamespace(stacked_widget=QStackedWidget(), nav_group=QButtonGroup(), tabs={})
    buttons = [QPushButton(str(i), win) for i in range(4)]
    for i, button in enumerate(buttons):
        button.setCheckable(True)
        dock.nav_group.addButton(button, i)
        dock.tabs[i] = QWidget()
        dock.stacked_widget.addWidget(dock.tabs[i])
    buttons[1].setVisible(False)
    for index, shown in ((0, 0), (3, 3), (1, 3), (2, 2)):
        UnifiedResearchDock.select_tab(dock, index)
        assert dock.stacked_widget.currentIndex() == shown
    win.close()


def test_help_center_banner_and_tutorials_tab(app, tmp_path, monkeypatch):
    from core.help.help_registry import HelpRegistry
    from core.help.models import TutorialDefinition, TutorialStep
    from gui.help.help_center_dialog import HelpCenterDialog

    ctx, hs, bus, _ = _make_ctx(tmp_path, monkeypatch, ai_enabled=True)
    hs.help_registry = HelpRegistry()
    hs.tutorial_registry.register(
        TutorialDefinition(
            id="t.demo",
            title="Demo Tutorial",
            estimated_minutes=3,
            steps=[TutorialStep(id="s", target_id="dock.notes", text="Hi")],
        )
    )
    ctx.theme_manager = None

    emitted = []
    bus.help_action_requested.connect(lambda i, p: emitted.append((i, p)))
    dlg = HelpCenterDialog(ctx)
    dlg.show_tutorials_tab()
    assert dlg._tabs.currentIndex() == 1
    assert dlg._tutorials_list.count() == 1
    assert "Start Walkthrough" in dlg._walkthrough_btn.text()

    dlg._on_open_walkthrough()
    assert emitted and emitted[-1][0] == HelpIntent.SHOW_WALKTHROUGH
    dlg.close()
