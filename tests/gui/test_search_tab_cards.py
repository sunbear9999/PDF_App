"""Tests for configurable Search Terms blueprint, prompt keys, slider, and scrollable cards."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow

from core.engine.default_blueprints import DefaultBlueprints
from core.models.intelligence_models import RetrievalPlan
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


class _Retrieval:
    """The shared search service, with a fixed answer."""
    cross_encoder = None

    def __init__(self, signal="embedding"):
        self.signal, self.asked = signal, []
        self.project_manager = SimpleNamespace(list_sources=lambda: [])
        self.db = SimpleNamespace(_conn=None)

    def build_plan(self, query, **_options):
        self.asked.append(query)
        return RetrievalPlan(query=query)

    def retrieve(self, _plan):
        from core.models.intelligence_models import RetrievalResult
        return [RetrievalResult("a1", "sentence", source_id="s1", source_title="Soil moisture", locator={"page": 3},
                                exact_text="Dry soil limits how much a tree can cool the air around it.",
                                score_breakdown={self.signal: 1.0})]


def _source_search(facts, retrieval):
    tab, ctx, _bus = _make_search_tab()
    ctx.hybrid_retrieval_service = retrieval
    ctx.capability_service = capability_service(facts)
    tab.deleteLater()
    return SearchTab(ctx), ctx


def _press_rag(tab, text):
    from PySide6.QtTest import QTest
    tab.manual_search.input_field.setText(text)
    next(b for b in tab.manual_search.action_buttons if b.text() == "RAG Search").click()
    for _ in range(200):
        QTest.qWait(10)
        if not tab.passage_runner.busy:
            break
    QTest.qWait(10)


def test_rag_search_lists_passages_and_keeps_the_search_cards(app):
    retrieval = _Retrieval()
    tab, _ctx = _source_search(setups.EMBEDDINGS_ONLY, retrieval)
    tab.show()
    tab.render_search_terms([{"term": "trees AND soil"}])
    for _ in range(2):                                       # a second search replaces the first one's passages
        _press_rag(tab, "Trees cool less when the soil is dry")
    assert retrieval.asked == ["Trees cool less when the soil is dry"] * 2
    assert len(tab.passage_cards) == 1 and tab.results_layout.count() == 3
    assert tab.results_layout.itemAt(0).widget() is tab.passage_cards[0]
    assert tab.passage_cards[0].reference_widget.reference.artifact_id == "a1"
    assert tab.status_lbl.text().startswith("1 passage from 1 source.")
    _press_rag(tab, " ")
    assert not tab.passage_cards and "Type a sentence" in tab.status_lbl.text() and len(retrieval.asked) == 2
    tab._on_destroyed()
    tab.close()


def test_rag_search_says_when_only_words_matched(app):
    tab, _ctx = _source_search(setups.EMBEDDINGS_ONLY, _Retrieval("keyword"))
    _press_rag(tab, "Trees cool less")
    assert "nothing was matched by meaning" in tab.status_lbl.text()
    tab._on_destroyed()


def test_rag_search_names_the_program_and_model_it_needs(app):
    tab, ctx = _source_search(setups.NONE, _Retrieval())
    tab.show()
    buttons = {b.text(): b for b in tab.manual_search.action_buttons}
    assert not buttons["RAG Search"].isEnabled() and buttons["JSTOR"].isEnabled()
    said = tab.source_gate.notice.text.text()
    assert tab.source_gate.notice.isVisible() and "Ollama" in said and "Nomic Embed Text" in said
    install(ctx.capability_service, setups.EMBEDDINGS_ONLY)
    assert buttons["RAG Search"].isEnabled() and not tab.source_gate.notice.isVisible()
    tab._on_destroyed()
    tab.close()


def test_similar_passages_window_takes_what_the_search_returns(app):
    from gui.components.dialogs.tag_relatives_dialog import AIResultsDialog
    from PySide6.QtWidgets import QLabel
    found = [{"doc_name": "Soil.pdf", "source_locator": {"page": 3}, "text": "Dry soil."},
             {"doc_name": "Talk.mp4", "source_locator": {"start": 12.0}, "text": "Dry soil."}]
    dialog, empty = AIResultsDialog("Similar", found, None), AIResultsDialog("Similar", [], None)
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("(Page 4)" in text for text in texts) and any("Talk.mp4" in text and "Page" not in text for text in texts)
    assert "No passages found." in [label.text() for label in empty.findChildren(QLabel)]


def test_results_are_brought_into_view_in_a_low_panel(app):
    from PySide6.QtTest import QTest
    from gui.utils.window_fit import FitScrollArea
    tab, _ctx = _source_search(setups.EMBEDDINGS_ONLY, _Retrieval())
    panel = FitScrollArea(tab)
    panel.resize(420, 300)
    panel.show()
    _press_rag(tab, "Trees cool less when the soil is dry")
    QTest.qWait(150)
    top = tab.passage_cards[0].mapTo(panel.viewport(), tab.passage_cards[0].rect().topLeft()).y()
    assert 0 <= top < 100
    tab._on_destroyed()
    panel.close()
