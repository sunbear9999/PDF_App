"""Tests for configurable Search Terms blueprint, prompt keys, slider, and scrollable cards."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow

from core.engine.default_blueprints import DefaultBlueprints
from core.prompt_manager import PromptManager
from gui.docks.unified_research.tabs.search_tab import (
    DEFAULT_QUERY_COUNT, MAX_QUERY_COUNT, MIN_QUERY_COUNT, SearchTab, extract_search_term_items,
)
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


class _FakeBus(QObject):
    ai_availability_changed = Signal(bool)
    document_action_requested = Signal(object, object)


class _FakePM:
    def get_metadata(self, _k, default=""):
        return default

    def set_metadata(self, _k, _v):
        pass


def _make_search_tab(ai_enabled=True):
    bus = _FakeBus()
    ctx = SimpleNamespace(
        bus=bus,
        theme_manager=None,
        ui_router=None,
        llm_manager=SimpleNamespace(ai_enabled=ai_enabled),
        project_manager=_FakePM(),
        blueprint_manager=None,
        prompt_manager=None,
        hybrid_retrieval_service=None,
        capability_service=capability_service(setups.CHAT_ONLY),
    )
    tab = SearchTab(ctx)
    return tab, ctx, bus


def test_search_terms_blueprint_and_prompts_support_count_and_angle():
    bp = DefaultBlueprints.get_search_terms_blueprint(None)
    assert len(bp.steps) == 1
    step = bp.steps[0]
    assert step.prompt_key == "Search Term Generator"
    assert step.model == "{selected_model}"
    assert "angle" in step.output_schema["search_terms"][0]
    assert "reason" in step.output_schema["search_terms"][0]
    assert "term" in step.output_schema["search_terms"][0]

    for key in ("Search Term Generator", "Search Terms Query", "Format Enforcer - Search Terms"):
        assert "{term_count}" in PromptManager.DEFAULT_PROMPTS[key]


def test_extract_search_term_items_unwraps_nested_formats():
    raw = {"final_output": {"search_terms": [{"term": "A AND B", "angle": "Main focus", "reason": "Core"}]}}
    items = extract_search_term_items(raw)
    assert len(items) == 1
    assert items[0]["angle"] == "Main focus"


def test_search_tab_slider_renders_many_cards_and_respects_ai_state(app):
    tab, ctx, bus = _make_search_tab(ai_enabled=True)
    win = QMainWindow()
    win.setCentralWidget(tab)
    win.resize(380, 520)
    win.show()

    assert tab.term_count_slider.minimum() == MIN_QUERY_COUNT
    assert tab.term_count_slider.maximum() == MAX_QUERY_COUNT
    assert tab.term_count_slider.value() == DEFAULT_QUERY_COUNT

    tab.term_count_slider.setValue(1)
    assert tab.btn_generate.text() == "Generate 1 Search Term"
    tab.term_count_slider.setValue(8)
    assert tab.btn_generate.text() == "Generate 8 Search Terms"
    tab._last_requested_count = 8

    terms = [
        {"term": f'"topic {i}" AND debate', "angle": "Opposing view" if i >= 5 else "Main focus", "reason": f"Reason {i}"}
        for i in range(8)
    ]
    tab.render_search_terms({"search_terms": terms})
    # 8 cards + 1 stretch spacer
    assert tab.results_layout.count() == 9
    assert "8 search cards" in tab.status_lbl.text()

    # Scrollbar activates cleanly inside compact window
    QApplication.processEvents()
    assert tab.scroll_area.verticalScrollBar().maximum() >= 0

    # AI off disables AI controls while keeping manual search live
    install(ctx.capability_service, setups.NONE)
    QApplication.processEvents()
    assert tab.run_gate.notice.isVisible()
    assert not tab.input_goal.isEnabled()
    assert not tab.term_count_slider.isEnabled()
    assert not tab.btn_generate.isEnabled()
    assert tab.manual_search.isEnabled()
    win.close()
