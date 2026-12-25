from PySide6.QtWidgets import (QCheckBox, QDockWidget, QWidget, QHBoxLayout, QVBoxLayout,
                             QDialog, QPushButton, QLabel, QFrame, QButtonGroup, QMenu, QTextEdit, QScrollArea, QLineEdit)
from PySide6.QtCore import QSize, Qt, Signal, QTimer
from PySide6.QtGui import QCursor, QAction
from gui.managers.dialog_manager import exec_as_modal, get_for_widget

from gui.docks.unified_research.components.context_filter_dialog import ContextFilterDialog
from gui.docks.unified_research.tabs.blueprint_editor_tab import BlueprintEditorTab
from gui.docks.unified_research.tabs.custom_tools_tab import CustomToolsTab
from .tabs.chat_tab import ChatTab
from .tabs.research_agent_tab import ResearchAgentTab
from .tabs.brainstorm_tab import BrainstormTab
from .tabs.search_tab import SearchTab
from .tabs.analysis_tab import AnalysisTab
from gui.components.process_monitor import ProcessMonitorWidget
from gui.components.flow_layout import FlowLayout
from gui.utils.layout_helpers import make_shrinkable
from gui.utils.window_fit import CurrentPageStack, FitScrollArea
import json
from gui.docks.unified_research.components.manifest_bubble import ProjectBriefDialog
from gui.docks.unified_research.components.history_renderer import ChatHistoryRenderer
from core.events.domains.document_events import DocumentEvent, DocumentEventPayload
from core.events.domains.workspace_events import WorkspaceEvent, WorkspaceEventPayload
from core.events.domains.project_events import ProjectEvent
from gui.utils.document_helpers import active_pdf_paths, prune_doc_names
from gui.icons import resolve, split_symbol, with_icon


# Indexing is the Intelligence "Embeddings" stage (run at import, from Intelligence, or from
# an "Index now" notice): this dock only reports coverage, it never indexes.
INDEX_STATUS_TIP = ("Meaning search covers indexed sources. Sources are indexed by Intelligence "
                    "(Embeddings) when imported; Papyrus offers \"Index now\" if a search needs more.")


class UnifiedResearchDock(QDockWidget):
    global_context_changed = Signal(list, list)

    def __init__(self, app_context, parent=None):
        super().__init__("Research Workspace", parent)
        self.setObjectName("UnifiedResearchDock")
        self.app_context = app_context
        self.project_manager = app_context.project_manager
        self.llm_manager = app_context.llm_manager
        self.bus = app_context.bus

        self.central_widget = QWidget()
        self.setWidget(self.central_widget)
        self.main_layout = QHBoxLayout(self.central_widget)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        line = QFrame()
        line.setFrameShape(QFrame.VLine)
        line.setFixedWidth(1)
        line.setStyleSheet("background-color: #444;")
        self.main_layout.addWidget(line)

        self.active_docs, self.active_tags = [], []
        self.tag_logic = "AND"
        self.theme = None
        self._plugin_tab_widgets = []
        # plugin_id → [(btn, widget, tab_id)]
        self._plugin_tab_map: dict = {}
        self._injected_tab_ids: set = set()

        self._build_sidebar()
        self._build_core_area()
        self._inject_plugin_tabs()

        # --- Subscribe to Global Events ---
        self.bus.pdf_switched.connect(self._on_pdf_switched_event)
        self.bus.document_added.connect(self._on_document_list_changed)
        self.bus.pdf_removed.connect(self._on_document_list_changed)
        self.bus.pdf_renamed.connect(self._on_document_list_changed)
        self.bus.project_loaded.connect(self._on_project_loaded)
        self.bus.plugin_unloaded.connect(self.remove_plugin_tabs)
        self.bus.plugin_loaded.connect(self._on_plugin_loaded)
        # Auto-update theme whenever the app theme changes
        self.bus.theme_changed.connect(self._on_bus_theme_changed)
        self.bus.active_model_changed.connect(self._on_active_model_changed)
        self.bus.intelligence_state_changed.connect(
            self._on_intelligence_state_changed
        )

    def _on_intelligence_state_changed(self, event, payload):
        if (
            event == "source_intelligence_updated"
            and isinstance(payload, dict)
            and payload.get("stage") == "embeddings"
        ):
            QTimer.singleShot(0, self.check_index_status)

    def _on_active_model_changed(self, event, payload):
        if hasattr(self, "lbl_model_default"):
            self.lbl_model_default.setText(f"Model: {self.app_context.get_active_ai_model() or 'Not set'}")

    def _open_bias_lab(self):
        from gui.docks.unified_research.components.bias_detector_dialog import BiasDetectorDialog
        dm = get_for_widget(self)
        if dm:
            dm.show(
                BiasDetectorDialog,
                key="bias_lab",
                singleton=True,
                factory=lambda: BiasDetectorDialog(
                    self.app_context,
                    self.theme,
                    self
                ),
            )

    def _on_pdf_switched_event(self, event: DocumentEvent, payload: DocumentEventPayload):
        if event == DocumentEvent.PDF_SWITCHED:
            self._on_pdf_switched(payload.path)

    def _on_document_list_changed(self, event, payload):
        if event in {DocumentEvent.DOCUMENT_ADDED, DocumentEvent.PDF_REMOVED, DocumentEvent.PDF_RENAMED}:
            self._prune_active_docs()
            self.check_index_status()

    def _on_project_loaded(self, event, payload):
        if event == ProjectEvent.LOADED:
            self._prune_active_docs()
            self.refresh_project_ui()

    def _prune_active_docs(self):
        self.active_docs = prune_doc_names(self.project_manager, self.active_docs)
        if self.project_manager:
            try:
                self.project_manager.set_metadata("active_rag_docs", json.dumps(self.active_docs))
            except Exception:
                pass
        if hasattr(self, "btn_filter"):
            with_icon(self.btn_filter, "settings", f"Filter Context ({len(self.active_docs)} Docs, {len(self.active_tags)} Tags)")

    def _on_bus_theme_changed(self, event, theme):
        if isinstance(theme, dict):
            self.update_theme(theme)

    def closeEvent(self, event):
        for widget in getattr(self, "_plugin_tab_widgets", []):
            if hasattr(widget, "_stop_loader"):
                widget._stop_loader()
            elif hasattr(widget, "_stop_worker"):
                widget._stop_worker()
        super().closeEvent(event)

    def _on_pdf_switched(self, pdf_path=None):
        """Safe wrapper to handle global event signals."""
        self.refresh_project_ui()

    def _build_sidebar(self):
        self.sidebar = QFrame()
        self.sidebar.setFixedWidth(50)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(4, 10, 4, 10)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        nav_items = [("chat", "Chat"), ("compass", "Research Agent"), ("idea", "Brainstorm"), ("search", "Search"),
                     ("chart", "Analysis"), ("toolbox", "Custom Tools"), ("tools", "Blueprint Editor")]

        for index, (name, label) in enumerate(nav_items):
            btn = with_icon(QPushButton(), name)
            btn.setToolTip(label)
            btn.setAccessibleName(label)
            btn.setCheckable(True)
            btn.setFixedSize(40, 44)
            btn.setStyleSheet("QPushButton { border: none; background: transparent; font-size: 11px; font-weight: bold; color: #888; } QPushButton:checked { color: #b366ff; }")
            btn.clicked.connect(lambda checked, idx=index: self.select_tab(idx))
            self.nav_group.addButton(btn, index)
            sidebar_layout.addWidget(btn)
        sidebar_layout.addStretch()
        self.nav_group.button(0).setChecked(True)
        rail = FitScrollArea(self.sidebar, smallest=QSize(50, 120))        # more tabs than height: scroll
        rail.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail.setFixedWidth(58)
        self.main_layout.addWidget(rail)

    def _build_core_area(self):
        core_widget = QWidget()
        core_layout = QVBoxLayout(core_widget)
        core_layout.setContentsMargins(0, 0, 0, 0)

        self.header = QFrame()
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(8, 4, 8, 4)
        header_layout.setSpacing(3)

        # Row 1: index status + centralized model defaults
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.lbl_status = with_icon(QLabel("Unindexed"), "dot_error")
        row1.addWidget(self.lbl_status)

        self.lbl_model_default = QLabel(f"Model: {self.app_context.get_active_ai_model() or 'Not set'}")
        row1.addWidget(self.lbl_model_default, 1)

        self.btn_default_models = QPushButton("Default Models")
        self.btn_default_models.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_default_models.clicked.connect(self._open_ai_setup)
        header_layout.addLayout(row1)
        make_shrinkable(self.lbl_model_default)

        # Row 2: action buttons
        row2 = FlowLayout()
        row2.addWidget(self.btn_default_models)

        self.btn_brief = with_icon(QPushButton("Manifest"), "note")
        self.btn_brief.clicked.connect(self._open_project_brief)
        row2.addWidget(self.btn_brief)

        self.btn_bias = with_icon(QPushButton("Bias Lab"), "balance")
        self.btn_bias.clicked.connect(self._open_bias_lab)
        row2.addWidget(self.btn_bias)

        self.btn_filter = with_icon(QPushButton("Filter Context"), "settings")
        self.btn_filter.clicked.connect(self._open_filter_dialog)
        row2.addWidget(self.btn_filter)
        header_layout.addLayout(row2)

        core_layout.addWidget(self.header)

        self.stacked_widget = CurrentPageStack()
        self.tab_chat = ChatTab(self.app_context, parent=self)
        self.tab_agent = ResearchAgentTab(self.app_context, parent=self)
        self.tab_plan = BrainstormTab(self.app_context, parent=self)
        self.tab_search = SearchTab(self.app_context, parent=self)
        self.tab_analysis = AnalysisTab(self.app_context, parent=self)
        self.tab_custom = CustomToolsTab(self.app_context, parent=self)
        self.tab_editor = BlueprintEditorTab(self.app_context, parent=self)

        for tab in [self.tab_chat, self.tab_agent, self.tab_plan, self.tab_search, self.tab_analysis, self.tab_custom, self.tab_editor]:
            self.stacked_widget.addWidget(tab)
        core_layout.addWidget(self.stacked_widget)

        # Wrap core_widget + no-AI overlay in a QStackedWidget for graceful degradation
        self._content_stack = CurrentPageStack()
        self._content_stack.addWidget(core_widget)       # index 0 — normal view
        self._content_stack.addWidget(self._build_no_ai_overlay())  # index 1 — setup prompt

        # Show the correct page based on current AI availability (Search tab stays usable without AI)
        self._ai_available = bool(getattr(self.llm_manager, "ai_enabled", True))
        self._update_ai_gate()

        self.bus.ai_availability_changed.connect(self._on_ai_availability_changed)
        self.main_layout.addWidget(self._content_stack)

    _MANUAL_ALLOWED_TABS = (3,)  # SearchTab (JSTOR / Scholar / Custom links work without AI)

    def select_tab(self, index: int) -> None:
        """Switch sidebar tab and update the AI-availability gate."""
        btn = self.nav_group.button(index)
        if btn is not None:
            btn.setChecked(True)
        self.stacked_widget.setCurrentIndex(index)
        self._update_ai_gate()

    def _update_ai_gate(self) -> None:
        if not hasattr(self, "_content_stack"):
            return
        idx = self.stacked_widget.currentIndex() if hasattr(self, "stacked_widget") else 0
        allow = getattr(self, "_ai_available", True) or idx in self._MANUAL_ALLOWED_TABS
        self._content_stack.setCurrentIndex(0 if allow else 1)

    def _build_no_ai_overlay(self) -> QWidget:
        """Placeholder shown when no AI backend is installed."""
        overlay = QWidget()
        lay = QVBoxLayout(overlay)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(12)

        icon = with_icon(QLabel(""), "ai")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setStyleSheet("font-size: 48px;")

        title = QLabel("No AI Backend Installed")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 18px; font-weight: 700;")

        body = QLabel(
            "AI features require a local language model backend.\n"
            "Install Ollama or llama.cpp to get started."
        )
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setWordWrap(True)
        body.setStyleSheet("font-size: 13px; color: #888; max-width: 320px;")

        btn = QPushButton("Set Up AI Features")
        btn.setFixedHeight(36)
        btn.setFixedWidth(200)
        btn.setStyleSheet(
            "background: #0078D7; color: #fff; border: none; "
            "border-radius: 6px; font-size: 13px; font-weight: 600;"
        )
        btn.clicked.connect(self._open_ai_setup)

        btn_search = QPushButton("Open Search (No AI Needed)")
        btn_search.setFixedHeight(32)
        btn_search.setFixedWidth(220)
        btn_search.clicked.connect(lambda: self.select_tab(3))

        lay.addStretch()
        lay.addWidget(icon)
        lay.addWidget(title)
        lay.addWidget(body)
        lay.addSpacing(8)
        lay.addWidget(btn, alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(btn_search, alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addStretch()
        return overlay

    def _open_ai_setup(self) -> None:
        from gui.components.dialogs.settings_dialog import GlobalSettingsDialog
        dm = getattr(self.app_context, "dialog_manager", None)
        if dm:
            dialog = dm.show(
                GlobalSettingsDialog,
                key="global_settings",
                singleton=True,
                factory=lambda: GlobalSettingsDialog(
                    self.app_context,
                    parent=self.parent(),
                ),
            )
            if hasattr(dialog, "focus_ai_setup"):
                dialog.focus_ai_setup()

    def _on_ai_availability_changed(self, available: bool) -> None:
        self._ai_available = bool(available)
        self._update_ai_gate()
        if available:
            self._on_active_model_changed(None, None)

    def _inject_plugin_tabs(self) -> None:
        """Inject research tabs contributed by plugins via PluginExtensionRegistry."""
        registry = getattr(self.app_context, "plugin_extension_registry", None)
        if not registry:
            return
        sidebar_layout = self.sidebar.layout()
        for spec in registry.get_research_tabs():
            if spec.tab_id in self._injected_tab_ids:
                continue  # Already injected (e.g. after plugin re-enable)
            try:
                widget = spec.factory(self.app_context) if spec.factory else None
                if widget is None:
                    print(f"[PluginTab] Warning: factory for '{spec.tab_id}' returned None — tab skipped")
                    continue
                self.stacked_widget.addWidget(widget)
                self._plugin_tab_widgets.append(widget)
                self._injected_tab_ids.add(spec.tab_id)
                from gui.theme.plugin_widgets import prepare_plugin_widget
                prepare_plugin_widget(
                    widget, getattr(spec, "plugin_id", ""), self.theme
                )

                # Sidebar nav button — use setCurrentWidget so indices don't matter
                btn = QPushButton()
                name = resolve(spec.icon) or split_symbol(spec.label)[0]
                if name:
                    with_icon(btn, name)
                else:
                    btn.setText(spec.icon or spec.label.split()[0])
                btn.setAccessibleName(spec.label)
                btn.setCheckable(True)
                btn.setFixedSize(40, 44)
                btn.setToolTip(spec.label)
                btn.setStyleSheet(
                    "QPushButton { border: none; background: transparent; font-size: 11px;"
                    " font-weight: bold; color: #888; }"
                    " QPushButton:checked { color: #b366ff; }"
                )
                plugin_id = getattr(spec, "plugin_id", "")
                if plugin_id:
                    btn.setProperty("papyrus_plugin_id", plugin_id)
                btn.clicked.connect(lambda checked, w=widget: self.stacked_widget.setCurrentWidget(w))
                self.nav_group.addButton(btn)
                # Insert before the stretch at the bottom of the sidebar
                sidebar_layout.insertWidget(sidebar_layout.count() - 1, btn)

                # Track for later removal
                if plugin_id:
                    self._plugin_tab_map.setdefault(plugin_id, []).append(
                        (btn, widget, spec.tab_id)
                    )

                # Register with AI output router if this tab has a target_id
                if spec.target_id and getattr(self.app_context, "ui_router", None):
                    self.app_context.ui_router.register_target(spec.target_id, widget)

            except Exception as exc:
                print(f"[PluginTab] Failed to inject tab '{spec.tab_id}': {exc}")

    def remove_plugin_tabs(self, plugin_id: str) -> None:
        """Remove all sidebar tabs and stacked widgets belonging to plugin_id."""
        entries = self._plugin_tab_map.pop(plugin_id, [])
        sidebar_layout = self.sidebar.layout()
        for btn, widget, tab_id in entries:
            try:
                # Switch away if currently showing this tab
                if self.stacked_widget.currentWidget() is widget:
                    self.stacked_widget.setCurrentIndex(0)
                    self.nav_group.button(0).setChecked(True)
                self.nav_group.removeButton(btn)
                sidebar_layout.removeWidget(btn)
                btn.setVisible(False)
                btn.deleteLater()
                self.stacked_widget.removeWidget(widget)
                if hasattr(widget, "_stop_loader"):
                    widget._stop_loader()
                elif hasattr(widget, "_stop_worker"):
                    widget._stop_worker()
                widget.close()
                widget.deleteLater()
                self._injected_tab_ids.discard(tab_id)
                if widget in self._plugin_tab_widgets:
                    self._plugin_tab_widgets.remove(widget)
            except RuntimeError:
                pass

    def _on_plugin_loaded(self, plugin_id: str) -> None:
        """Re-inject tabs for a plugin that was just enabled."""
        self._inject_plugin_tabs()

    def load_tab_history(self, tab_widget, tab_id):
        """Universally rebuilds chat UI for any tab from the SQLite history."""
        if not self.project_manager: return

        if hasattr(tab_widget, 'load_paged_history'):
            tab_widget.load_paged_history()

    def clear_tab_history(self, tab_widget, tab_id):
        """Universally wipes SQLite history and clears the UI for a specific tab."""
        if not self.project_manager: return

        self.project_manager.clear_chat_history(tab_id)

        if hasattr(tab_widget, 'chat_layout'):
            while tab_widget.chat_layout.count() > 1:
                item = tab_widget.chat_layout.takeAt(0)
                if item.widget(): item.widget().deleteLater()

    def refresh_project_ui(self):
        """Initializes or reloads the UI state from the active project database."""
        self.check_index_status()
        self.load_tab_history(self.tab_chat, "chat_dock")
        self.load_tab_history(self.tab_plan, "brainstorm_dock")
        self.load_tab_history(self.tab_custom, "custom_tools_tab")

    # --- THE UNIVERSAL "SEND TO" MENU ATTACHER ---
    def attach_send_to_menu(self, text_browser_widget):
        """Attaches a custom context menu to any text widget to send text between tabs."""
        text_browser_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        text_browser_widget.customContextMenuRequested.connect(lambda pos: self._show_send_menu(text_browser_widget, pos))

    def _show_send_menu(self, widget, pos):
        menu = widget.createStandardContextMenu()
        selected_text = widget.textCursor().selectedText().strip()
        if selected_text:
            menu.addSeparator()
            send_menu = QMenu("Send to Tab...", menu)

            chat_action = with_icon(QAction("Chat", menu), "chat")
            chat_action.triggered.connect(lambda: self.route_text_to_tab(selected_text, 0))
            send_menu.addAction(chat_action)

            plan_action = with_icon(QAction("Plan", menu), "idea")
            plan_action.triggered.connect(lambda: self.route_text_to_tab(selected_text, 2))
            send_menu.addAction(plan_action)

            search_action = with_icon(QAction("Search", menu), "search")
            search_action.triggered.connect(lambda: self.route_text_to_tab(selected_text, 3))
            send_menu.addAction(search_action)

            menu.addMenu(send_menu)
            from gui.components.todo_add_points import add_chat_claim_action
            add_chat_claim_action(menu, self.app_context, selected_text, widget)
        menu.exec_(widget.mapToGlobal(pos))

    def route_text_to_tab(self, text, tab_idx):
        self.nav_group.button(tab_idx).setChecked(True)
        self.stacked_widget.setCurrentIndex(tab_idx)
        target = self.stacked_widget.widget(tab_idx)
        if hasattr(target, 'inject_text'): target.inject_text(text)

    def update_theme(self, theme):
        self.theme = theme
        self.sidebar.setStyleSheet(f"background-color: {theme.get('bg_panel', '#222')}; border-right: 1px solid {theme.get('border', '#444')};")
        self.header.setStyleSheet(f"background-color: {theme.get('bg_input', '#2b2b2b')}; border-bottom: 1px solid {theme.get('border', '#444')};")
        self.central_widget.setStyleSheet(f"background-color: {theme.get('bg_main', '#1e1e1e')}; color: {theme.get('text_main', '#fff')};")

        # Apply standard styling to the remaining top header widgets
        widget_style = f"background-color: {theme.get('bg_panel', '#333')}; color: {theme.get('text_main', '#fff')}; border: 1px solid {theme.get('border', '#444')}; padding: 4px 8px; border-radius: 4px;"

        self.lbl_model_default.setStyleSheet(f"color: {theme.get('text_main', '#fff')};")
        self.btn_default_models.setStyleSheet(widget_style)
        self.btn_brief.setStyleSheet(widget_style)
        self.btn_bias.setStyleSheet(widget_style)
        self.btn_filter.setStyleSheet(widget_style)

        # Pass theme safely to child tabs
        if hasattr(self, 'tab_chat'): self.tab_chat.update_theme(theme)
        if hasattr(self, 'tab_agent'): self.tab_agent.update_theme(theme)
        if hasattr(self, 'tab_plan'): self.tab_plan.update_theme(theme)
        if hasattr(self, 'tab_search'): self.tab_search.update_theme(theme)
        if hasattr(self, 'tab_analysis'): self.tab_analysis.update_theme(theme)
        if hasattr(self, 'tab_editor'): self.tab_editor.update_theme(theme)
        if hasattr(self, 'tab_custom'): self.tab_custom.update_theme(theme)
        for widget in getattr(self, "_plugin_tab_widgets", []):
            plugin_id = widget.property("papyrus_plugin_id")
            if plugin_id:
                from gui.theme.plugin_widgets import prepare_plugin_widget
                prepare_plugin_widget(widget, plugin_id, theme)
            elif hasattr(widget, "apply_theme"):
                widget.apply_theme(theme)

        self.check_index_status()

        # Loop over the existing chat widgets and update their colors without destroying history
        for tab in [self.tab_chat, self.tab_agent, self.tab_plan, self.tab_custom]:
            if hasattr(tab, 'chat_layout'):
                for i in range(tab.chat_layout.count()):
                    widget = tab.chat_layout.itemAt(i).widget()
                    if hasattr(widget, 'update_theme'):
                        widget.update_theme(theme)

    def _open_project_brief(self):
        dm = get_for_widget(self)
        if dm:
            dm.show(
                ProjectBriefDialog,
                key="project_brief",
                singleton=True,
                factory=lambda: ProjectBriefDialog(self.project_manager, self.theme, self),
            )
        else:
            exec_as_modal(ProjectBriefDialog(self.project_manager, self.theme, self))

    def _open_filter_dialog(self):
        self._prune_active_docs()
        if not self.active_docs and active_pdf_paths(self.project_manager):
            self.active_docs = active_pdf_paths(self.project_manager)

        # Collect plugin RAG sources from the extension registry
        plugin_rag_sources = []
        ext_registry = getattr(self.app_context, "plugin_extension_registry", None)
        if ext_registry and hasattr(ext_registry, "get_rag_source_filters"):
            for spec in ext_registry.get_rag_source_filters():
                raw = self.project_manager.get_metadata(
                    f"rag_source_enabled:{spec.source_id}", "true"
                )
                plugin_rag_sources.append({
                    "id": spec.source_id,
                    "label": spec.label,
                    "description": spec.description,
                    "enabled": raw != "false",
                })

        dialog = ContextFilterDialog(
            self.project_manager,
            self.active_docs,
            self.active_tags,
            self.tag_logic,
            self.theme,
            self,
            plugin_rag_sources=plugin_rag_sources,
        )

        def _on_accepted():
            try:
                self.active_docs, self.active_tags, self.tag_logic = dialog.get_results()
                self.project_manager.set_metadata("active_rag_docs", json.dumps(self.active_docs))
                self.project_manager.set_metadata("active_rag_tags", json.dumps(self.active_tags))
                self.project_manager.set_metadata("active_rag_tag_logic", self.tag_logic)
                doc_count = len(self.active_docs)
                tag_count = len(self.active_tags)
                with_icon(self.btn_filter, "settings", f"Filter Context ({doc_count} Docs, {tag_count} Tags)")
            except RuntimeError:
                pass

        dialog.accepted.connect(_on_accepted)
        dm = get_for_widget(self)
        if dm:
            dm.show_instance(dialog)
        else:
            if exec_as_modal(dialog):
                _on_accepted()

    def check_index_status(self):
        """Show canonical per-source indexing coverage."""
        proj_path = self.project_manager.project_filepath if self.project_manager else None
        if proj_path and self.llm_manager:
            try:
                service = getattr(self.app_context, "index_app_service", None)
                status = (
                    service.status_snapshot(active_pdf_paths(self.project_manager))
                    if service else None
                )
                if status and status.get("is_indexed"):
                    with_icon(self.lbl_status, "dot_ok", f"Indexed ({status['indexed_sources']}/{status['total_sources']})"
                    )
                    self.lbl_status.setToolTip(INDEX_STATUS_TIP)
                    color = self.theme['success'] if self.theme and 'success' in self.theme else "#00cc66"
                    self.lbl_status.setStyleSheet(f"font-weight: bold; margin-right: 15px; color: {color};")
                else:
                    indexed = int((status or {}).get("indexed_sources") or 0)
                    total = int((status or {}).get("total_sources") or 0)
                    # Indexed sources are searchable even while others wait.
                    with_icon(self.lbl_status, "dot_warning" if indexed else "dot_error",
                              f"Partly indexed ({indexed}/{total})" if indexed
                              else f"Unindexed (0/{total})" if total else "Unindexed")
                    self.lbl_status.setToolTip(INDEX_STATUS_TIP)
                    color = self.theme['warning'] if self.theme and 'warning' in self.theme else "#ffaa00"
                    self.lbl_status.setStyleSheet(f"font-weight: bold; margin-right: 15px; color: {color};")
            except Exception:
                with_icon(self.lbl_status, "dot_error", "Unindexed")
