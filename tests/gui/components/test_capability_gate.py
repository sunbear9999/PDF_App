"""Greyed-out controls, the reason beside them and the link to AI Setup."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QVBoxLayout, QWidget

from gui.components import capability_gate
from gui.components.capability_gate import CapabilityGate, add_gated_action
from tests import capability_helpers as setups
from tests.capability_helpers import capability_service, install


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def opened(monkeypatch):
    targets = []
    monkeypatch.setattr(capability_gate, "open_ai_setup", lambda ctx, target="", parent=None: targets.append(target))
    return targets


def _window(facts, source="ai.chat"):
    ctx = SimpleNamespace(capability_service=capability_service(facts))
    window = QWidget()
    layout = QVBoxLayout(window)
    button = QPushButton("Send", window)
    button.setToolTip("Send the question")
    gate = CapabilityGate(ctx, source, [button], window)
    layout.addWidget(button)
    layout.addWidget(gate.notice)
    return ctx, window, button, gate


def test_control_follows_an_installation_without_a_restart(app, opened):
    ctx, window, button, gate = _window(setups.NONE)
    window.show()
    assert not button.isEnabled() and gate.notice.isVisible()
    assert "Ollama" in gate.notice.text.text() and "Ollama" in button.toolTip()
    gate.notice.link.click()
    assert opened == ["backend:ollama"]
    install(ctx.capability_service, setups.CHAT_ONLY)
    assert button.isEnabled() and not gate.notice.isVisible()
    assert button.toolTip() == "Send the question"
    window.close()


def test_other_code_cannot_switch_a_blocked_control_on_but_its_wish_is_kept(app):
    ctx, window, button, _gate = _window(setups.NONE)
    button.setEnabled(False)
    button.setEnabled(True)
    assert not button.isEnabled()
    install(ctx.capability_service, setups.CHAT_ONLY)
    assert button.isEnabled()
    button.setEnabled(False)                    # a run started
    install(ctx.capability_service, setups.EVERYTHING)
    assert not button.isEnabled()
    window.close()


def test_menu_offers_one_link_for_entries_with_the_same_need(app, opened):
    ctx = SimpleNamespace(capability_service=capability_service(setups.NONE))
    menu, ran = QMenu(), []
    for text in ("Outline", "Groups"):
        add_gated_action(menu, ctx, "ai.workspace_tools", text, lambda: ran.append(1))
    texts = [action.text() for action in menu.actions()]
    assert [action.isEnabled() for action in menu.actions()].count(True) == 1
    link = next(action for action in menu.actions() if action.isEnabled())
    link.trigger()
    assert opened == ["backend:ollama"] and not ran, texts


def test_improvements_are_shown_without_switching_anything_off(app, opened):
    ctx = SimpleNamespace(capability_service=capability_service(setups.NONE))
    window = QWidget()
    button = QPushButton(window)
    gate = CapabilityGate(ctx, "evidence.find", [button], window, improvements=True)
    window.show()
    assert button.isEnabled() and gate.notice.isVisible() and "Works now" in gate.notice.text.text()
    window.close()


def test_import_dialog_greys_out_stages_that_need_a_model(app, opened):
    from gui.components.dialogs.processing_import_dialog import ProcessingImportDialog
    from tests.gui.components.test_processing_setup_dialogs_gui import _ctx
    ctx = _ctx()
    ctx.capability_service = capability_service(setups.NONE)
    dialog = ProcessingImportDialog("deep", app_context=ctx, paths=["/a/paper.pdf"])
    dialog.override_group.setChecked(True)
    meaning, names = dialog.checks["embeddings"], dialog.checks["entities"]
    assert not meaning.isEnabled() and not meaning.isChecked()
    assert names.isEnabled() and names.isChecked()
    assert dialog.selection()["stage_overrides"] == {}      # greyed out is not a choice of the user
    assert "Embeddings" not in dialog.preview.text().split("Entity")[0]
    dialog.show()
    assert dialog.setup_gate.notice.isVisible() and "Ollama" in dialog.setup_gate.notice.text.text()
    install(ctx.capability_service, setups.EMBEDDINGS_ONLY)
    assert meaning.isEnabled() and meaning.isChecked() and not dialog.setup_gate.notice.isVisible()
    dialog.close()


def test_stage_table_shows_a_stage_without_its_model_as_off(app):
    from gui.components.processing_stage_table import ProcessingStageTable
    table = ProcessingStageTable()
    row = {"stage": "embeddings", "label": "Embeddings", "status": "missing", "selected": True,
           "readiness": "blocked_model", "readiness_detail": "Embeddings needs Ollama."}
    table.set_plan([row])
    choice = table.item(0, 0)
    assert choice.checkState() == Qt.CheckState.Unchecked
    assert not choice.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert table.item(0, 3).text() == "needs setup" and "Ollama" in table.item(0, 3).toolTip()


@pytest.mark.parametrize("saved", [False, True])
def test_hidden_features_leave_the_sidebar_but_saved_analyses_stay_readable(app, monkeypatch, saved):
    from PySide6.QtWidgets import QButtonGroup, QStackedWidget
    from core.registries import release_availability
    from gui.docks.unified_research.unified_dock import (TAB_AGENT, TAB_ANALYSIS, TAB_EDITOR, TAB_TOOLS,
                                                         UnifiedResearchDock)
    monkeypatch.delenv(release_availability.ENV, raising=False)
    window = QWidget()
    dock = SimpleNamespace(nav_group=QButtonGroup(window), stacked_widget=QStackedWidget(window),
                           btn_bias=QPushButton("Bias Lab", window), tab_analysis=SimpleNamespace(has_saved_results=lambda: saved))
    dock.select_tab = lambda index: UnifiedResearchDock.select_tab(dock, index)
    for index in range(7):
        button = QPushButton(str(index), window)
        button.setCheckable(True)
        dock.nav_group.addButton(button, index)
        dock.stacked_widget.addWidget(QWidget())
    dock.stacked_widget.setCurrentIndex(TAB_AGENT)
    UnifiedResearchDock._apply_release(dock)
    assert dock.nav_group.button(TAB_AGENT).isHidden() and dock.stacked_widget.currentIndex() == 0
    assert dock.nav_group.button(TAB_ANALYSIS).isHidden() is not saved
    assert dock.nav_group.button(TAB_TOOLS).isHidden() and dock.nav_group.button(TAB_EDITOR).isHidden()
    assert dock.btn_bias.isHidden()
    window.close()
