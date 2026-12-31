# gui/docks/unified_research/tabs/search_tab.py
import os
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QPushButton,
    QScrollArea, QSlider, QTextEdit, QVBoxLayout, QWidget,
)

from gui.components.artifact_actions import bind_artifact_action
from gui.components.artifact_tasks import ArtifactTaskRunner
from gui.components.capability_gate import CapabilityGate
from gui.components.external_search import EXTERNAL_SEARCH_BUTTONS, custom_template, external_search_url
from gui.components.flow_layout import FlowLayout
from gui.components.passage_search import passage_runner
from gui.docks.unified_research.components.universal_search_components import (
    ReusableCitationCard, ReusableTermCard, UniversalSearchBar,
)
from gui.docks.unified_research.tabs.base_tab import BaseTab
from gui.utils.document_helpers import active_pdf_paths
from gui.icons import with_icon

MIN_QUERY_COUNT = 1
MAX_QUERY_COUNT = 12
DEFAULT_QUERY_COUNT = 5
CARD_SPACING = 8
SOURCE_SEARCH = "rag"
MIN_SEARCH_CHARS = 3
RESULTS_HEIGHT = 260             # room for a passage and its buttons


def extract_search_term_items(terms_list):
    """Unwrap dicts returned by LLM JSON schemas into a plain list of items."""
    if isinstance(terms_list, dict):
        if "final_output" in terms_list:
            return extract_search_term_items(terms_list["final_output"])
        if isinstance(terms_list.get("search_terms"), list):
            return terms_list["search_terms"]
        for value in terms_list.values():
            if isinstance(value, list):
                return value
        return [terms_list]
    return list(terms_list or [])


class SearchTab(BaseTab):
    def __init__(self, app_context, parent=None):
        super().__init__(app_context, target_id="search_tab", parent=parent)
        self._last_requested_count = DEFAULT_QUERY_COUNT
        self._build_ui()
        self.citation_runner = ArtifactTaskRunner(app_context, self, service_name="hybrid_retrieval_service")
        self.citation_runner.completed.connect(self._citations_ready)
        self.citation_runner.failed.connect(lambda error: with_icon(self.status_lbl, "", f"Citation search: {error}"))
        self.passage_cards: list = []
        self.passage_runner = passage_runner(app_context, self)
        self.passage_runner.completed.connect(self._passages_ready)
        self.passage_runner.failed.connect(lambda error: with_icon(self.status_lbl, "error", f"The search failed: {error}"))
        self.destroyed.connect(self._on_destroyed)
        closing = getattr(getattr(app_context, "bus", None), "project_clearing_started", None)
        if closing is not None:
            closing.connect(self._project_closing)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # 1. Manual search (always works — no AI required)
        manual_buttons = [*EXTERNAL_SEARCH_BUTTONS, ("RAG Search", SOURCE_SEARCH)]
        self.manual_search = UniversalSearchBar(
            title="Write Your Own Search Terms (Works Without AI):",
            placeholder='e.g. ("public libraries" OR "reading rooms") AND immigration',
            buttons=manual_buttons,
            theme=self.theme,
        )
        self.manual_search.search_requested.connect(self._handle_manual_search)
        layout.addWidget(self.manual_search)
        self._gate_source_search(layout)

        self.sep = QFrame()
        self.sep.setFrameShape(QFrame.Shape.HLine)
        self.sep.setFixedHeight(1)
        layout.addWidget(self.sep)

        # 2. Optional AI Query Generator
        self._build_ai_block(layout)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        # 3. Scrollable cards output area (gracefully handles any number of cards)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setMinimumHeight(RESULTS_HEIGHT)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results_container = QWidget()
        self.results_layout = QVBoxLayout(self.results_container)
        self.results_layout.setContentsMargins(2, 2, 6, 4)
        self.results_layout.setSpacing(CARD_SPACING)
        self.results_layout.addStretch(1)
        self.scroll_area.setWidget(self.results_container)
        layout.addWidget(self.scroll_area, 1)

    def _gate_source_search(self, layout: QVBoxLayout) -> None:
        """Only the search by meaning needs a model; the websites beside it do not."""
        button = next(button for button, (_label, engine) in
                      zip(self.manual_search.action_buttons, self.manual_search.buttons_config) if engine == SOURCE_SEARCH)
        button.setToolTip(bind_artifact_action(self.app_context, self, "research.search_sources", "RAG Search",
                                               self.search_sources, "toolbar:research"))
        self.source_gate = CapabilityGate(self.app_context, "search.meaning", [button], self)
        layout.addWidget(self.source_gate.notice)

    def _build_ai_block(self, layout: QVBoxLayout) -> None:
        header_layout = QHBoxLayout()
        header_layout.addWidget(with_icon(QLabel("<b>Optional AI Query Generator:</b>"), "ai"))
        header_layout.addStretch()
        self.btn_settings = with_icon(QPushButton("Custom Link"), "settings")
        self.btn_settings.clicked.connect(self._edit_custom_url)
        header_layout.addWidget(self.btn_settings)
        layout.addLayout(header_layout)

        gate_place = QVBoxLayout()
        layout.addLayout(gate_place)

        self.input_goal = QTextEdit()
        self.input_goal.setPlaceholderText(
            "Describe your topic—you can ask for a mix, e.g. '3 queries for my main focus "
            "and 2 specifically looking for opposing views or critiques…'"
        )
        self.input_goal.setMaximumHeight(82)
        layout.addWidget(self.input_goal)

        slider_row = FlowLayout()
        self.count_label = QLabel(f"Search cards: {DEFAULT_QUERY_COUNT}")
        self.count_label.setToolTip("Choose how many search cards to generate (1–12).")
        self.term_count_slider = QSlider(Qt.Orientation.Horizontal)
        self.term_count_slider.setRange(MIN_QUERY_COUNT, MAX_QUERY_COUNT)
        self.term_count_slider.setValue(DEFAULT_QUERY_COUNT)
        self.term_count_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.term_count_slider.setTickInterval(1)
        self.term_count_slider.setMinimumWidth(140)
        self.term_count_slider.setMaximumWidth(260)
        self.term_count_slider.setToolTip(
            "Pick 1–12 search cards. In your prompt, you can ask for a split such as "
            "3 on your main focus and 2 on opposing views."
        )
        self.term_count_slider.valueChanged.connect(self._on_term_count_changed)
        slider_row.addWidget(self.count_label)
        slider_row.addWidget(self.term_count_slider)
        layout.addLayout(slider_row)

        options_layout = FlowLayout()
        self.chk_advanced = QCheckBox("Scan indexed citations too")
        self.chk_advanced.setToolTip(
            "Also search indexed citation-bearing passages. Run Citations in Intelligence → Processing first."
        )
        self.btn_generate = QPushButton(f"Generate {DEFAULT_QUERY_COUNT} Search Terms")
        self.btn_generate.clicked.connect(self._trigger_ai_search)
        options_layout.addWidget(self.chk_advanced)
        options_layout.addWidget(self.btn_generate)
        layout.addLayout(options_layout)
        gate_place.addWidget(self.gate_run(
            "ai.search_terms", [self.btn_generate, self.input_goal, self.term_count_slider]))

    def _on_term_count_changed(self, value: int) -> None:
        self.count_label.setText(f"Search cards: {value}")
        noun = "Term" if value == 1 else "Terms"
        self.btn_generate.setText(f"Generate {value} Search {noun}")

    def _handle_manual_search(self, engine, text):
        if engine == SOURCE_SEARCH:
            self.search_sources()
        elif text:
            self._execute_external_search(engine, text)

    def search_sources(self) -> None:
        """Passages of this project that mean what was typed; the newest search replaces the one before."""
        text = self.manual_search.input_field.text().strip()
        if not self.source_gate.available:
            return
        self._clear_passages()
        if len(text) < MIN_SEARCH_CHARS:
            with_icon(self.status_lbl, "info", "Type a sentence or a few words first.")
        elif self.passage_runner.start("find", query=text, meaning_first=True):
            with_icon(self.status_lbl, "hourglass", "Searching your sources…")
        else:
            with_icon(self.status_lbl, "info", "Open a project first.")

    def _passages_ready(self, _operation: str) -> None:
        result, self.passage_runner.result = self.passage_runner.result or {}, None
        items = result.get("items") or []
        for place, item in enumerate(items):
            self.passage_cards.append(self._add_citation_card(item["source_title"], item["text"], None, item, place))
        if not items:
            with_icon(self.status_lbl, "info", "Nothing found. Try other words, or check in Intelligence → Processing "
                                               "that your sources are indexed.")
            return
        sources = len({item["source_id"] or item["source_title"] for item in items})
        found = f"{len(items)} passage{'s' if len(items) != 1 else ''} from {sources} source{'s' if sources != 1 else ''}"
        how = "" if result.get("by_meaning") else ", found by their words only: nothing was matched by meaning"
        with_icon(self.status_lbl, "success", f"{found}{how}.")
        self.scroll_area.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self, self._bring_results_up)

    def _bring_results_up(self) -> None:
        """In a low panel the results lie below its edge, where a finished search looks like none."""
        place = self.parentWidget()
        while place is not None and not isinstance(place, QScrollArea):
            place = place.parentWidget()
        if place is not None:
            top = self.status_lbl.mapTo(place.widget(), self.status_lbl.rect().topLeft()).y()
            place.verticalScrollBar().setValue(top - CARD_SPACING)

    def _clear_passages(self) -> None:
        self.passage_runner.cancel()
        for card in self.passage_cards:
            self.results_layout.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.passage_cards = []

    def _project_closing(self, *_args) -> None:
        """Passages of the project that is closing say nothing about the next one."""
        self._clear_passages()
        with_icon(self.status_lbl, "", "")

    def _execute_external_search(self, engine, text):
        url = external_search_url(engine, text, custom_template(self.project_manager))
        if url:
            QDesktopServices.openUrl(QUrl(url))
            from gui.components.todo_add import resolve_linked
            from gui.components.todo_requests import term_ref
            resolve_linked(self.app_context, "search_term", term_ref(text), f"Searched {engine}")

    def _edit_custom_url(self):
        current = self.project_manager.get_metadata(
            "custom_search_url", "https://en.wikipedia.org/w/index.php?search={term}"
        )
        new_url, ok = QInputDialog.getText(
            self, "Edit Custom Database URL", "Use {term} where the search query should go:", text=current
        )
        if ok and new_url:
            self.project_manager.set_metadata("custom_search_url", new_url)

    def _clear_results(self):
        self.citation_runner.cancel()
        self._clear_passages()
        while self.results_layout.count() > 1:
            item = self.results_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def render_search_terms(self, terms_list):
        """Called automatically by UI Router when the 'search_terms' format is received."""
        items = extract_search_term_items(terms_list)
        rendered = 0
        for t in items:
            if isinstance(t, dict):
                clean_term = str(t.get("term") or t.get("query") or "").strip()
                reason = str(t.get("reason") or t.get("description") or "").strip()
                angle = str(t.get("angle") or "").strip()
            else:
                clean_term, reason, angle = str(t).strip(), "", ""
            if not clean_term:
                continue
            card = ReusableTermCard(clean_term, reason, EXTERNAL_SEARCH_BUTTONS, self.theme, angle=angle)
            card.action_requested.connect(self._term_card_action)
            self.results_layout.insertWidget(self.results_layout.count() - 1, card)
            rendered += 1

        req = self._last_requested_count
        if rendered == req:
            with_icon(self.status_lbl, "success", f"Generated {rendered} search card{'s' if rendered != 1 else ''}")
        else:
            with_icon(self.status_lbl, "success", f"Generated {rendered} of {req} requested search cards (scroll to inspect all)"
            )
        self.btn_generate.setEnabled(True)
        self.scroll_area.verticalScrollBar().setValue(0)

    def _term_card_action(self, action, data):
        if action == "search_external":
            self._execute_external_search(data["engine"], data["term"])
        elif action == "add_todo":
            from gui.components.todo_add import add_to_todo
            from gui.components.todo_requests import term_request
            request = term_request(data["term"], data.get("description", ""), data.get("angle", ""),
                                   EXTERNAL_SEARCH_BUTTONS)
            add_to_todo(self.app_context, request, interactive=bool(data.get("interactive")), parent=self)

    def receive_ai_payload(self, payload: dict):
        if payload.get("type") == "search_terms":
            if not payload.get("success", True):
                with_icon(self.status_lbl, "error", "Could not parse generated search terms.")
                self.btn_generate.setEnabled(True)
                return
            self.render_search_terms(payload.get("items", []))
            return
        super().receive_ai_payload(payload)

    def _add_citation_card(self, doc_name, text, score, metadata=None, place=None):
        """Above the spacer at the end, or at ``place``."""
        card = ReusableCitationCard(
            doc_name, text, score, metadata=metadata, theme=self.theme, app_context=self.app_context
        )
        card.action_requested.connect(
            lambda action, data: self._jump_to_source(data["doc_name"], data["text"])
            if action == "jump" else None
        )
        self.results_layout.insertWidget(self.results_layout.count() - 1 if place is None else place, card)
        return card

    def _citations_ready(self, operation):
        if not self.citation_runner.result:
            with_icon(self.status_lbl, "", "No indexed citation passages matched. Check Citations in Intelligence → Processing."
            )
        for item in self.citation_runner.result or []:
            self._add_citation_card(
                item.get("source_title", ""), item.get("exact_text", ""), item.get("score"), item
            )

    def _trigger_ai_search(self):
        goal = self.input_goal.toPlainText().strip()
        if not goal or not self.run_gate.available:
            return
        count = int(self.term_count_slider.value())
        self._last_requested_count = count
        self._clear_results()
        self.btn_generate.setEnabled(False)
        with_icon(self.status_lbl, "hourglass", f"Generating {count} search queries…")

        if self.chk_advanced.isChecked():
            allowed_docs = active_pdf_paths(self.project_manager)
            self.citation_runner.start("search_citations", query=goal, allowed_docs=allowed_docs)

        from core.engine.default_blueprints import DefaultBlueprints
        blueprint = self.blueprint_manager.get_blueprint(
            "Search Terms", lambda: DefaultBlueprints.get_search_terms_blueprint(self.prompt_manager)
        )
        self.send_to_pipeline(blueprint, {"goal": goal, "term_count": count})

    def _jump_to_source(self, doc_name, text):
        pm = self.project_manager
        target_path = next((p for p in active_pdf_paths(pm) if doc_name in os.path.basename(p)), None)
        if target_path:
            from core.events.domains.document_events import DocumentIntent, DocumentPayload
            self.app_context.bus.document_action_requested.emit(
                DocumentIntent.FIND_TEXT, DocumentPayload(path=target_path, text=text))

    def _on_destroyed(self) -> None:
        self.citation_runner.shutdown()
        self.passage_runner.shutdown()

    def update_theme(self, theme):
        super().update_theme(theme)
        theme = theme or {}
        input_style = (
            f"background-color: {theme.get('bg_input', '#2b2b2b')}; "
            f"color: {theme.get('text_main', '#fff')}; "
            f"border: 1px solid {theme.get('border', '#444')}; padding: 4px; border-radius: 4px;"
        )
        self.input_goal.setStyleSheet(input_style)
        self.btn_generate.setStyleSheet(
            f"background-color: {theme.get('accent', '#b366ff')}; font-weight: bold; "
            f"color: white; padding: 6px 12px; border: none; border-radius: 4px;"
        )
        self.btn_settings.setStyleSheet(
            f"background-color: transparent; color: {theme.get('text_muted', '#aaa')}; border: none;"
        )
        self.sep.setStyleSheet(f"background-color: {theme.get('border', '#444')};")
        self.chk_advanced.setStyleSheet("background: transparent; font-weight: bold;")
        self.scroll_area.setStyleSheet("background: transparent; border: none;")
        self.results_container.setStyleSheet("background: transparent;")
        self.status_lbl.setStyleSheet(f"font-weight: bold; color: {theme.get('accent', '#b366ff')};")
        if hasattr(self, "manual_search"):
            self.manual_search.update_theme(theme)
        for i in range(self.results_layout.count()):
            w = self.results_layout.itemAt(i).widget()
            if w is not None and hasattr(w, "update_theme"):
                w.update_theme(theme)
