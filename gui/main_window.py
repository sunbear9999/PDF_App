# gui/main_window.py
import os
import sys
import json
from PySide6.QtWidgets import (QMainWindow, QApplication, QFileDialog, QMessageBox,
                               QWidget, QVBoxLayout)
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtCore import QByteArray, QSettings, QSize, Qt, QTimer

from core.engine.ui_router import BlueprintUIRouter
from gui.components.source_viewer_host import SourceViewerHost
from gui.components.source_viewer_builtins import register_builtin_source_viewers
from gui.components.process_monitor import ProcessMonitorWidget
from gui.theme.theme import ThemeManager
from gui.components.dialogs.prompt_editor_dialog import PromptEditorDialog
from gui.components.dialogs.tag_manager_dialog import TagManagerDialog
from gui.components.universal_overlay import UniversalInternalOverlay
from gui.managers.knowledge_review_controller import KnowledgeReviewController
from gui.managers.layout_manager import LayoutManager
from gui.components.main_toolbar import MainToolbar
from gui.icons import with_icon
from gui.components.pdf_anchor_navigation import show_pdf_anchor
from core.events.domains.project_events import ProjectIntent, ProjectPayload

# Smaller than any supported screen (1366x768 at 200% is 683x384); docks scroll below their natural size.
MINIMUM_SIZE = QSize(640, 380)


class MainWindow(QMainWindow):
    # ADD `core` to the signature
    def __init__(self, core):
        super().__init__()

        self.core = core # Save the reference
        self.setObjectName("PapyrusMainWindow")
        self.setWindowTitle("Papyrus - Ethical, Offline Research Assistant")
        self._apply_smart_window_size()
        self.settings = QSettings("PDFMultitool", "Workspace")
        self._restore_window_geometry()
        self.theme_manager = ThemeManager()
        self.current_file_path = None

        # 1. Map pointers from PapyrusCore (Replaces all instantiation!)
        self.bus = core.bus
        self.process_registry = core.process_registry
        self.project_manager = core.project_manager
        self.shared_llm_manager = core.llm_manager
        self.prompt_manager = core.prompt_manager
        self.step_manager = core.step_manager
        self.blueprint_registry = core.blueprint_registry
        self.blueprint_manager = core.blueprint_manager
        self.workflow_node_type_registry = core.workflow_node_type_registry
        self.dictionary_manager = core.dictionary_manager
        self.citation_manager = core.citation_manager
        self.active_ai_model = ""

        self.workspace_ai_tools_registry = core.workspace_ai_tools_registry
        self.workspace_node_type_registry = core.workspace_node_type_registry
        self.ontology_registry = getattr(core, "ontology_registry", None)
        self.workspace_service = core.workspace_service
        self.workspace_graph_service = core.workspace_graph_service

        # --- IMPORTANT LEGACY HOOK ---
        # Keep this for now so the ProjectManager can still warn the Viewer before saving
        self.project_manager.main_window = self

        # Build AppContext early so dock registration and MainToolbar can access it
        from gui.app_context import AppContext
        self.app_context = AppContext.from_core(core)

        # 2. Setup the GUI Managers
        from gui.managers.dock_manager import DockManager
        self.dock_manager = DockManager(self)
        self.layout_manager = LayoutManager(self)
        from gui.managers.dock_registry import register_default_docks, register_plugin_docks
        register_default_docks(self.dock_manager, self)
        register_plugin_docks(self.dock_manager, self.app_context)

        # 3. Initialize GUI-dependent services locally
        from core.services.gui_bridge.workspace_annotation_service import WorkspaceAnnotationService
        from core.services.gui_bridge.workspace_ai_service import WorkspaceAIService
        from gui.components.dialogs.reference_note_dialog import open_reference_note
        from gui.components.dialogs.linked_note_dialog import open_linked_note, open_linked_notes
        self.workspace_annotation_service = WorkspaceAnnotationService(self, self.bus,
            reference_note_opener=lambda reference, body, **kwargs: open_reference_note(self.app_context, reference, body, **kwargs),
            linked_note_manager=lambda identity: (open_linked_notes(self.app_context, identity, parent=self) if isinstance(identity, (list, tuple)) else open_linked_note(self.app_context, identity, parent=self)))
        self.workspace_ai_service = WorkspaceAIService(
            self, self.workspace_service, self.workspace_graph_service,
            self.workspace_annotation_service, self.workspace_ai_tools_registry,
            event_bus=self.bus,
            parent=self,
        )
        self.app_context.workspace_annotation_service = self.workspace_annotation_service
        self.app_context.workspace_ai_service = self.workspace_ai_service
        self.workspace_ai_service.error.connect(_workspace_ai_error)

        from core.services.gui_bridge.ai_bootstrap_service import AIBootstrapService
        self.ai_bootstrap_service = AIBootstrapService(self)

        register_builtin_source_viewers(self.app_context)
        self.viewer = SourceViewerHost(app_context=self.app_context)
        self._register_builtin_locate_handlers()


        # 3. CONFIGURE DOCKS
        self.setDockOptions(
            QMainWindow.DockOption.AllowNestedDocks |
            QMainWindow.DockOption.AnimatedDocks |
            QMainWindow.DockOption.AllowTabbedDocks |
            QMainWindow.DockOption.GroupedDragging
        )
        self.setDockNestingEnabled(True)
        # 4. SET CENTRAL WIDGET PROPERLY
        self.central_wrapper = QWidget()
        self.central_layout = QVBoxLayout(self.central_wrapper)
        self.central_layout.setContentsMargins(0, 0, 0, 0)
        self.central_layout.setSpacing(0)
        self.setCentralWidget(self.central_wrapper)
        self.central_wrapper.hide()         # empty: shown, it takes the width the docks leave over


        # 6. BUILD UI
        self.process_monitor = ProcessMonitorWidget(self.process_registry, self.theme_manager.get_theme(), app_context=self.app_context, parent=self)
        self.top_toolbar = MainToolbar(self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.top_toolbar)
        from gui.managers.workspace_builder import WorkspaceBuilder
        WorkspaceBuilder(self).build()

        # Connect Theme Manager — also relay into the EventBus so BaseDock
        # subclasses (including future plugin docks) auto-receive theme changes.
        self.theme_manager.theme_changed.connect(self.update_theme)
        self.theme_manager.theme_changed.connect(
            lambda theme: self.bus.theme_changed.emit("theme_changed", theme)
        )
        self.update_theme(self.theme_manager.get_theme())

        # Timers
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(lambda: self.bus.project_action_requested.emit(ProjectIntent.SAVE, ProjectPayload()))
        self.autosave_timer.start(5 * 60 * 1000)

        # Unload plugins cleanly on exit
        QApplication.instance().aboutToQuit.connect(self.core._unload_plugins)

        # Centralized dialog lifetime management.  Must be created before any
        # dialogs are opened (including the startup help dialog).
        from gui.managers.dialog_manager import DialogManager
        self.dialog_manager = DialogManager(self, parent=self)
        QApplication.instance().aboutToQuit.connect(self.dialog_manager.close_all)


        # DELAY THE STARTUP: Wait 50ms for the 0x0 window to physically draw on screen
        # before attempting to calculate tabbed dock layouts.
        QTimer.singleShot(50, self._run_startup_sequence)
        self.universal_overlay = UniversalInternalOverlay(self.app_context, self.theme_manager.get_theme(), self)
        self.ui_router = BlueprintUIRouter(self)
        self.ui_router.register_target("floating", self.universal_overlay)

        # Wire GUI-only references into AppContext so docks/tabs don't need MainWindow
        self.app_context.ui_router = self.ui_router
        self.app_context.theme_manager = self.theme_manager
        self.app_context.viewer = self.viewer
        self.app_context.dialog_manager = self.dialog_manager
        self.knowledge_review_controller = KnowledgeReviewController(self.app_context,self)
        self.app_context.dock_manager = self.dock_manager
        self.app_context.workspace_annotation_service = self.workspace_annotation_service
        self.app_context.workspace_ai_service = self.workspace_ai_service
        self.app_context.active_model = self._get_active_ai_model()
        # plugin_extension_registry is already set from from_core(), but sync it in case
        # plugins registered dock specs before app_context was created
        if not self.app_context.plugin_extension_registry:
            self.app_context.plugin_extension_registry = getattr(core, "plugin_extension_registry", None)

        # Register any AI renderers contributed by plugins
        if self.app_context.plugin_extension_registry:
            from gui.components.base.ai_output_factory import AIOutputWidgetFactory
            from gui.theme.plugin_widgets import prepare_plugin_widget
            for payload_type, spec in self.app_context.plugin_extension_registry.get_ai_renderers().items():
                def themed_factory(
                    payload, parent=None, *, _factory=spec.factory,
                    _plugin_id=spec.plugin_id,
                ):
                    widget = _factory(payload, parent)
                    return prepare_plugin_widget(
                        widget, _plugin_id, self.theme_manager.get_theme()
                    )

                AIOutputWidgetFactory.register(payload_type, themed_factory)

        # Register any themes contributed by plugins
        if self.app_context.plugin_extension_registry:
            for theme_spec in self.app_context.plugin_extension_registry.get_themes():
                self.theme_manager.register_plugin_theme(
                    theme_spec.name, theme_spec.theme_dict, theme_spec.plugin_id
                )

        # Wire UIEventCoordinator (replaces direct bus connections from MainWindow)
        from gui.managers.ui_event_coordinator import UIEventCoordinator
        self._ui_coordinator = UIEventCoordinator(self, self.app_context, parent=self)
        from gui.managers.ocr_prompt_coordinator import OcrPromptCoordinator
        self._ocr_prompt_coordinator = OcrPromptCoordinator(self.app_context, self, parent=self)
        from gui.managers.memory_consumer_bridge import MemoryConsumerBridge
        from gui.managers.ui_stall_monitor import UiStallMonitor
        self._memory_bridge = MemoryConsumerBridge(getattr(core, "memory_manager_service", None), parent=self)
        self._stall_monitor = UiStallMonitor(core.user_data_dir, parent=self)

        # Wire GUI-dependent pieces into the services that now live in PapyrusCore
        self.workflow_runner_service = core.workflow_runner_service
        self.workflow_runner_service.set_ui_router(self.ui_router)
        self.workflow_runner_service.set_model_provider(self._get_active_ai_model)
        self.research_agent_service = core.research_agent_service
        self.research_agent_service.model_provider = self._get_active_ai_model

        if hasattr(self, "workspace_ai_service"):
            self.workspace_ai_service.workflow_runner_service = self.workflow_runner_service
        self.bus.status_message_requested.connect(
            lambda msg, duration=3000: self.statusBar().showMessage(msg, duration)
        )

        # KeybindingRegistry – central keyboard-shortcut management
        from gui.managers.keybinding_registry import KeybindingRegistry, build_builtin_key_specs
        self.keybinding_registry = KeybindingRegistry(core.user_data_dir, parent=self)
        self.keybinding_registry.register_many(build_builtin_key_specs())
        self.app_context.keybinding_registry = self.keybinding_registry

        # Inject GUI-side deps into PackService now that all three are ready
        pack_svc = getattr(self.app_context, "pack_service", None)
        if pack_svc is not None:
            pack_svc.configure_gui_services(
                theme_manager=self.theme_manager,
                keybinding_registry=self.keybinding_registry,
                layout_manager=self.layout_manager,
            )

        # Keyboard shortcuts (core + plugin)
        from gui.managers.shortcut_manager import ShortcutManager
        self._shortcut_manager = ShortcutManager(self)
        self._shortcut_manager.register_core_shortcuts()
        self._shortcut_manager.register_plugin_shortcuts()

        # Help & Tutorial GUI coordinator
        from gui.help.help_gui_coordinator import HelpGUICoordinator
        self._help_gui_coordinator = HelpGUICoordinator(self, self.app_context, parent=self)

        # ActionRegistry + ContextMenuRegistry
        from gui.registry.action_spec import ActionRegistry
        from gui.registry.context_menu_registry import ContextMenuRegistry
        from gui.registry.extension_spec_bridge import bridge_plugin_extensions
        self._action_registry = ActionRegistry()
        self._context_menu_registry = ContextMenuRegistry(self._action_registry)
        if self.app_context.plugin_extension_registry:
            bridge_plugin_extensions(
                self.app_context.plugin_extension_registry,
                self._action_registry,
            )
        self.app_context.action_registry = self._action_registry
        self.app_context.context_menu_registry = self._context_menu_registry
        from gui.components.dialogs.memory_tab import register_memory_actions
        register_memory_actions(self.app_context, self)

        # Toasts: the one presenter of NotificationService (api.notify included).
        from gui.components.notification_wiring import install_toasts
        self._toast_manager = install_toasts(self, self.app_context)
        # Methodology Library: notice buttons, shortcut, and adding the included books in the background.
        from gui.components.methodology.commands import install as install_methodology
        install_methodology(self.app_context, self)
        from gui.components.dialogs.missing_files_dialog import install as install_missing_files
        install_missing_files(self.app_context, self)

        # Source evaluation — show the metadata prompt dialog on the main thread
        self.bus.source_eval_state_changed.connect(self._on_source_eval_state_changed)

        # Plugin lifecycle: sweep widgets when a plugin is unloaded (hot-reload)
        self.bus.plugin_unloaded.connect(self.dock_manager.remove_plugin_docks)
        self.bus.plugin_unloaded.connect(self.dock_manager.sweep_plugin_toolbar_buttons)
        self.bus.plugin_unloaded.connect(self._sweep_plugin_toolbar_widgets)
        self.bus.plugin_unloaded.connect(self.theme_manager.unregister_plugin_themes)
        self.bus.plugin_unloaded.connect(self._on_plugin_unloaded_keybindings)
        # Re-register plugin themes when a plugin is hot-reloaded
        self.bus.plugin_loaded.connect(self._register_plugin_themes)
        self.bus.plugin_loaded.connect(self._register_loaded_plugin_ui)
        self.bus.plugin_unloaded.connect(self._action_registry.remove_plugin)

        # Active controller timer management
        from gui.managers.plugin_controller_manager import PluginControllerManager
        self._plugin_controller_manager = PluginControllerManager(
            core.ontology_registry, self.bus, parent=self, app_context=self.app_context
        )
        self.bus.plugin_loaded.connect(self._plugin_controller_manager.on_plugin_loaded)
        self.bus.plugin_unloaded.connect(self._plugin_controller_manager.teardown_plugin)

        # Register representative UI targets for F1 / What's This? / tutorials
        self._register_help_targets()

        # Ctrl+P command palette – bound via KeybindingRegistry so it's editable
        from gui.components.command_palette import CommandPalette
        self._command_palette = CommandPalette(self)
        self.keybinding_registry.bind(
            "app.command_palette",
            self._command_palette.show_palette,
            self,
        )


    def _register_builtin_locate_handlers(self) -> None:
        """
        Register the built-in "jump to source" handlers for pdf/video/audio
        so plugin_extension_registry.get_citation_source_handler(source_type)
        always resolves for the built-in formats — the single dispatch point
        used by SourceViewerHost.jump_to_source, the citation dock, and note
        bubbles (see chat_streamer.py::add_bubble). Registered here (not in
        core/papyrus_core.py) because the callback needs a live reference to
        self.viewer, and core must never import/depend on gui.

        Closing over self.viewer directly is simpler than threading a viewer
        reference through AppContext.
        """
        registry = getattr(self.app_context, "plugin_extension_registry", None)
        if registry is None:
            return
        from core.plugins.extension_registry import CitationSourceHandlerSpec

        def _pdf_locate(locator: dict, ctx) -> None:
            viewer = self.viewer
            if viewer is None:
                return
            pdf_viewer = getattr(viewer, "pdf_viewer", viewer)
            anchor = locator.get("anchor") or {}
            if anchor.get("navigable") and locator.get("path"):
                # Resolved anchor: open by source path and highlight the exact
                # recorded occurrence; never fall back to text search.
                show_pdf_anchor(pdf_viewer, locator["path"], anchor.get("spans") or [])
                return
            if not locator.get("legacy_search") and hasattr(viewer, "jump_to_source"):
                # Free-text quote (e.g. a chat citation): resolve it to a
                # recorded passage first; the host falls back to search.
                viewer.jump_to_source(locator.get("doc_name", ""), locator.get("quote", ""))
            elif hasattr(pdf_viewer, "jump_to_source"):
                # Host fallback: fuzzy search directly on the PDF viewer
                # (never back through the host, which would recurse).
                pdf_viewer.jump_to_source(locator.get("doc_name", ""), locator.get("quote", ""))

        def _video_locate(locator: dict, ctx) -> None:
            viewer = self.viewer
            if viewer is None:
                return
            source_id = locator.get("source_id")
            path = locator.get("path")
            spans = (locator.get("anchor") or {}).get("spans") or []
            timestamp = next(
                (span["time_start"] for span in spans if span.get("time_start") is not None),
                None,
            )
            if timestamp is None:
                timestamp = self._timestamp_for_video_quote(source_id, locator.get("quote", ""))
            if hasattr(viewer, "jump_to_video"):
                viewer.jump_to_video(source_id=source_id, path=path, timestamp=timestamp)

        if registry.get_citation_source_handler("pdf") is None:
            registry.add_citation_source_handler(
                CitationSourceHandlerSpec(source_type="pdf", callback=_pdf_locate)
            )
        if registry.get_citation_source_handler("video") is None:
            registry.add_citation_source_handler(
                CitationSourceHandlerSpec(source_type="video", callback=_video_locate)
            )
        if registry.get_citation_source_handler("audio") is None:
            registry.add_citation_source_handler(
                CitationSourceHandlerSpec(source_type="audio", callback=_video_locate)
            )

        def _image_locate(locator: dict, ctx) -> None:
            viewer = self.viewer
            image_viewer = getattr(viewer, "_viewers", {}).get("image") if viewer else None
            if image_viewer is not None and hasattr(image_viewer, "jump_to_source"):
                image_viewer.jump_to_source(locator.get("doc_name", ""), locator.get("quote", ""))

        if registry.get_citation_source_handler("image") is None:
            registry.add_citation_source_handler(
                CitationSourceHandlerSpec(source_type="image", callback=_image_locate)
            )

    def _timestamp_for_video_quote(self, source_id, quote):
        """
        Match a quoted passage against a video/audio transcript to find its
        timestamp. Relocated verbatim from the old
        SourceViewerHost._timestamp_for_video_quote — same substring-match
        algorithm, just invoked via the handler registry now.
        """
        pm = getattr(self.app_context, "project_manager", None)
        transcript = pm.get_video_transcript(source_id) if pm and source_id and hasattr(pm, "get_video_transcript") else {}
        needle = " ".join((quote or "").lower().split())
        if not needle:
            return 0
        for segment in transcript.get("segments", []) or []:
            text = " ".join(str(segment.get("text", "")).lower().split())
            if needle in text or text in needle:
                return float(segment.get("start", 0) or 0)
        words = needle.split()
        if len(words) > 6:
            partial = " ".join(words[:6])
            for segment in transcript.get("segments", []) or []:
                if partial in " ".join(str(segment.get("text", "")).lower().split()):
                    return float(segment.get("start", 0) or 0)
        return 0

    def _register_help_targets(self) -> None:
        """Register stable UITargetRegistry targets for key UI regions."""
        hs = getattr(self.app_context, "help_service", None)
        if hs is None:
            return
        reg = hs.ui_target_registry
        dm = self.dock_manager

        # Toolbar buttons
        toolbar = getattr(self, "top_toolbar", None)
        if toolbar:
            if hasattr(toolbar, "btn_project"):
                reg.register_widget("toolbar.project_btn", toolbar.btn_project,
                                    topic_id="core.project.create_open")
            if hasattr(toolbar, "btn_help"):
                reg.register_widget("toolbar.help_btn", toolbar.btn_help,
                                    topic_id="core.help.whats_this")
            if hasattr(toolbar, "btn_tag_manager"):
                reg.register_widget("toolbar.tag_manager_btn", toolbar.btn_tag_manager,
                                    topic_id="core.tags.overview")
            for target_id, attr, topic in (
                ("toolbar.research_btn", "btn_research", "core.chat.overview"),
                ("toolbar.workspace_btn", "btn_workspaces", "core.workspace.overview"),
                ("toolbar.essays_btn", "btn_essays", "core.essay.overview"),
                ("toolbar.intelligence_btn", "btn_intelligence", "core.intelligence.overview"),
                ("toolbar.other_tools_btn", "btn_other_tools", "core.papyrus.overview"),
            ):
                btn = getattr(toolbar, attr, None)
                if btn is not None:
                    reg.register_widget(target_id, btn, topic_id=topic)

        # Helper: first inner widget of the research dock
        def _research():
            ws = dm.get_instances("research")   # the Research Assistant is itself the dock
            return ws[0] if ws else None

        def _intelligence():
            ws = dm.get_inner_widgets("intelligence")
            return ws[0] if ws else None

        def _intel_view(view_id: str):
            dock = _intelligence()
            tabs = getattr(dock, "tabs", None)
            if tabs is None:
                return None
            for idx in range(tabs.count()):
                w = tabs.widget(idx)
                if w is not None and w.property("intelligence_view_id") == view_id:
                    return w
            return None

        # Top-level dock resolvers
        reg.register_resolver(
            "dock.research",
            _research,
            topic_id="core.chat.overview",
        )
        reg.register_resolver(
            "dock.notes",
            lambda: next(iter(dm.get_inner_widgets("notes")), None),
            topic_id="core.notes.overview",
        )
        reg.register_resolver(
            "dock.workspace",
            lambda: next(iter(dm.get_inner_widgets("workspaces")), None),
            topic_id="core.workspace.overview",
        )
        reg.register_resolver(
            "dock.intelligence",
            _intelligence,
            topic_id="core.intelligence.artifact_review",
        )
        reg.register_resolver(
            "dock.essays",
            lambda: next(iter(dm.get_inner_widgets("essays")), None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "dock.scratchpads",
            lambda: next(iter(dm.get_inner_widgets("scratchpads")), None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "dock.source_viewer",
            lambda: getattr(self, "pdf_dock", None),
            topic_id="core.documents.import",
        )

        # Search tab anchors (work with or without AI)
        reg.register_resolver(
            "research.search_tab",
            lambda: getattr(_research(), "tab_search", None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "search.manual_bar",
            lambda: getattr(getattr(_research(), "tab_search", None), "manual_search", None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "search.input_goal",
            lambda: getattr(getattr(_research(), "tab_search", None), "input_goal", None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "search.btn_generate",
            lambda: getattr(getattr(_research(), "tab_search", None), "btn_generate", None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "search.term_count_slider",
            lambda: getattr(getattr(_research(), "tab_search", None), "term_count_slider", None),
            topic_id="core.help.research_walkthrough",
        )

        # Intelligence reading-list & on-this-page anchors
        reg.register_resolver(
            "intelligence.on_this_page",
            lambda: _intel_view("on_this_page"),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "intelligence.reading_list",
            lambda: _intel_view("reading_list"),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "reading_list.concepts",
            lambda: getattr(_intel_view("reading_list"), "boxes", None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "reading_list.run_btn",
            lambda: getattr(_intel_view("reading_list"), "run_button", None),
            topic_id="core.help.research_walkthrough",
        )
        reg.register_resolver(
            "reading_list.results",
            lambda: getattr(_intel_view("reading_list"), "tabs", None)
            or _intel_view("reading_list"),
            topic_id="core.help.research_walkthrough",
        )

        # Analysis tab inner widgets (exist once the research dock is open)
        reg.register_resolver(
            "analysis.run_button",
            lambda: getattr(getattr(_research(), "tab_analysis", None), "btn_run", None),
            topic_id="core.analysis.intelligence_graphs",
        )
        reg.register_resolver(
            "analysis.template_selector",
            lambda: getattr(getattr(_research(), "tab_analysis", None), "combo_templates", None),
            topic_id="core.analysis.templates",
        )
        reg.register_resolver(
            "dock.research.blueprint_editor",
            lambda: getattr(_research(), "tab_editor", None),
            topic_id="core.blueprint.overview",
        )

        # Tutorials point at the controls that open docks and tabs instead of opening them.
        from gui.help.guidance_targets import install_guidance
        install_guidance(reg, self, self.app_context)

    def show_source_viewer(self) -> None:
        dock = getattr(self, "pdf_dock", None)
        if dock:
            dock.show()
            dock.raise_()

    def toggle_source_viewer(self) -> None:
        dock = getattr(self, "pdf_dock", None)
        if not dock:
            return
        dock.setVisible(not dock.isVisible())
        if dock.isVisible():
            dock.raise_()

    def _halt_pdf_viewer(self, path):
        """Called by ProjectManager before saving the active PDF to stop the render worker."""
        if getattr(self, 'current_file_path', None) == path:
            viewer = getattr(self, 'viewer', None)
            if viewer:
                if viewer.worker and viewer.worker.isRunning():
                    viewer.worker.stop()
                    viewer.worker.quit()
                    if not viewer.worker.wait(3000):
                        viewer.worker.terminate()
                return viewer
        return None

    def _get_active_ai_model(self):
        role_svc = getattr(self.core, "model_role_service", None)
        if role_svc:
            try:
                model = role_svc.resolve_role("main_answer_model")
                if model:
                    return model
            except Exception:
                pass
        ai_setup = getattr(self.core, "ai_setup_service", None)
        if ai_setup:
            try:
                model = ai_setup.get_default_chat_model()
                if model:
                    return model
            except Exception:
                pass
        models = self.shared_llm_manager.get_available_models() or []
        return models[0] if models else ""

    def _load_active_ai_model(self):
        return self._get_active_ai_model()

    def _greet(self):
        """The Welcome Center, once the last project is open and no message waits for an answer."""
        from core.events.domains.help_events import HelpIntent, HelpPayload
        from gui.help.welcome_center import nothing_else_is_asking, shows_at_startup
        if not shows_at_startup():
            return
        if nothing_else_is_asking():
            self.bus.help_action_requested.emit(HelpIntent.SHOW_WELCOME, HelpPayload())
        else:
            QTimer.singleShot(1000, self, self._greet)

    def _run_startup_sequence(self):
        settings = QSettings("PDFMultitool", "Workspace")
        last_project_path = settings.value("last_project_path", "")
        import os
        if last_project_path and os.path.exists(last_project_path):
            # 🔥 FIX: Use the background service to load the project!
            self.bus.project_action_requested.emit(ProjectIntent.LOAD, ProjectPayload(path=last_project_path))
        else:
            if hasattr(self, 'layout_manager'):
                self.layout_manager.restore_last_session()
        QTimer.singleShot(500, self, self._greet)

    def show_help_window(self, initial_tab_index=0):
        from core.events.domains.help_events import HelpIntent, HelpPayload
        self.bus.help_action_requested.emit(HelpIntent.SHOW_CENTER, HelpPayload())

    def _apply_smart_window_size(self):
        """First start: most of the screen. ``_restore_window_geometry`` then applies the saved size."""
        screen = QApplication.primaryScreen()
        if not screen:
            self.setMinimumSize(MINIMUM_SIZE)
            self.resize(1200, 800)
            return
        available = screen.availableGeometry()
        self.setMinimumSize(MINIMUM_SIZE.boundedTo(available.size()))
        width, height = int(available.width() * 0.9), int(available.height() * 0.9)
        self.setGeometry(available.x() + (available.width() - width) // 2,
                         available.y() + (available.height() - height) // 2, width, height)

    def _restore_window_geometry(self) -> None:
        """Last size and place; back to the default when that spot is no longer on any screen."""
        saved = self.settings.value("window_geometry")
        if isinstance(saved, QByteArray) and not saved.isEmpty() and self.restoreGeometry(saved):
            frame = self.frameGeometry()
            if not any(screen.availableGeometry().intersects(frame) for screen in QApplication.screens()):
                self._apply_smart_window_size()

    def _on_source_eval_state_changed(self, event, payload) -> None:
        from core.events.domains.evaluation_events import SourceEvalEvent
        if event != SourceEvalEvent.METADATA_REQUESTED:
            return
        from gui.components.dialogs.metadata_request_dialog import MetadataRequestDialog
        theme = None
        try:
            theme = self.theme_manager.get_theme()
        except Exception:
            pass
        dlg = MetadataRequestDialog(
            pdf_path=getattr(payload, "pdf_path", ""),
            correlation_id=getattr(payload, "correlation_id", ""),
            missing_fields=getattr(payload, "missing_fields", []),
            prefill_doi=getattr(payload, "doi", None),
            prefill_journal=getattr(payload, "journal", None),
            theme=theme,
            parent=self,
        )
        from gui.managers.dialog_manager import exec_as_modal
        exec_as_modal(dlg)

    def _register_loaded_plugin_ui(self, plugin_id: str) -> None:
        from gui.managers.dock_registry import register_plugin_docks
        from gui.registry.extension_spec_bridge import bridge_plugin_extensions

        registry = self.app_context.plugin_extension_registry
        if registry:
            register_plugin_docks(self.dock_manager, self.app_context, plugin_id=plugin_id)
            bridge_plugin_extensions(registry, self._action_registry, plugin_id=plugin_id)
        self._shortcut_manager.register_plugin_shortcuts(plugin_id)

    def _register_plugin_themes(self, plugin_id: str = "") -> None:
        """Re-register plugin themes from the extension registry (called after hot-reload)."""
        reg = getattr(self.app_context, "plugin_extension_registry", None)
        if not reg:
            return
        for spec in reg.get_themes():
            if plugin_id and spec.plugin_id != plugin_id:
                continue
            self.theme_manager.register_plugin_theme(spec.name, spec.theme_dict, spec.plugin_id)

    def _sweep_plugin_toolbar_widgets(self, plugin_id: str) -> None:
        """Remove main-toolbar buttons tagged with papyrus_plugin_id == plugin_id."""
        from PySide6.QtWidgets import QPushButton
        toolbar = getattr(self, "toolbar", None)
        if toolbar is None:
            return
        for btn in toolbar.findChildren(QPushButton):
            if btn.property("papyrus_plugin_id") == plugin_id:
                toolbar.removeAction(toolbar.widgetForAction(btn))
                btn.deleteLater()

    def toggle_full_screen(self):
        from PySide6.QtCore import Qt

        if self.isFullScreen():
            # 1. Forcefully strip ALL window states (including maximized and fullscreen)
            self.setWindowState(Qt.WindowState.WindowNoState)

            # 2. Tell the OS to restore the window
            self.showNormal()

            # 3. THE X11 WAKEUP HACK:
            # Because the Chromium OpenGL context makes XFCE stubborn, we force a
            # microscopic resize. This forces the OS window manager to redraw the borders.
            self.resize(self.width() - 1, self.height())
            self.resize(self.width() + 1, self.height())
        else:
            self.setWindowState(Qt.WindowState.WindowFullScreen)
            self.showFullScreen()

        # 4. Safely update the UI Button
        if hasattr(self, 'btn_fullscreen'):
            now_full = self.isFullScreen()
            self.top_toolbar._icon_button(self.btn_fullscreen, "fullscreen_exit" if now_full else "fullscreen",
                                          "Exit Full Screen" if now_full else "Full Screen")

    def _on_plugin_unloaded_keybindings(self, plugin_id: str) -> None:
        if hasattr(self, "keybinding_registry"):
            self.keybinding_registry.unregister_plugin(plugin_id)

    def _open_settings(self) -> None:
        from gui.components.dialogs.settings_dialog import GlobalSettingsDialog
        self.dialog_manager.show(
            GlobalSettingsDialog,
            key="global_settings",
            singleton=True,
            factory=lambda: GlobalSettingsDialog(
                self.app_context, parent=self
            ),
        )

    def _open_prompt_editor(self):
        self.dialog_manager.show(
            PromptEditorDialog,
            key="prompt_editor",
            singleton=True,
            factory=lambda: PromptEditorDialog(self.prompt_manager, self, app_context=self.app_context),
        )

    def _open_tag_manager(self):
        dialog = TagManagerDialog(self)

        def _on_tag_manager_finished() -> None:
            if hasattr(self, "doc_explorer"):
                self.doc_explorer.refresh_tag_filter()
            for r in self.dock_manager.get_instances("research"):
                if hasattr(r, "refresh_project_ui"):
                    r.refresh_project_ui()

        dialog.finished.connect(_on_tag_manager_finished)
        self.dialog_manager.show_instance(dialog, key="tag_manager")

    def _on_theme_changed(self, theme_name):
        if not theme_name:
            return
        self.theme_manager.set_theme(theme_name)

    def open_theme_manager(self):
        """Open the Theme Manager dialog (create, edit, delete custom/plugin themes)."""
        self.theme_manager.open_theme_manager(parent=self)

    def update_theme(self, theme):
        self.top_toolbar.setStyleSheet(f"background-color: {theme['bg_panel']}; border-bottom: 1px solid {theme['border']};")
        if hasattr(self, "ocr_banner"):
            self.ocr_banner.setStyleSheet(f"background-color: {theme['warning']}; border-bottom: 1px solid {theme['border']};")
            self.lbl_ocr_banner.setStyleSheet("font-weight: bold; color: #1e1e1e; border: none;")
        self.dock_manager.broadcast_theme(theme)
        if hasattr(self.viewer, "update_theme"):
            try:
                self.viewer.update_theme(theme)
            except RuntimeError:
                pass
        if hasattr(self, "process_monitor"):
            self.process_monitor.set_theme(theme)
        from gui.theme.global_styles import get_global_stylesheet
        self.setStyleSheet(get_global_stylesheet(theme))
        if hasattr(self, "_toast_manager"):
            self._toast_manager.update_theme(theme)
        if hasattr(self, "_command_palette"):
            self._command_palette.update_theme(theme)

    def broadcast_note_added(self):
        self._mark_current_dirty()
        for notes_view in self.dock_manager.get_inner_widgets("notes"):
            notes_view.refresh_notes()
        for ws_view in self.dock_manager.get_inner_widgets("workspaces"):
            ws_view.save_workspace_state()

    def _show_save_indicator(self):
        """Displays visual confirmation that the master database successfully committed."""
        self.statusBar().showMessage("Project saved successfully.", 3000)
        if hasattr(self, 'btn_save'):
            with_icon(self.btn_save, "success", "Saved!")
            from PySide6.QtCore import QTimer
            QTimer.singleShot(2000, lambda: with_icon(self.btn_save, "save", ""))

    def _mark_current_dirty(self):
        if self.current_file_path:
            self.project_manager.mark_dirty(self.current_file_path)


    def _confirm_close_with_locked_files(self) -> bool:
        """After Save: PDFs another program holds could not be updated. Say where the changes are."""
        from PySide6.QtWidgets import QMessageBox
        from core.services.project.document_saver import recovery_path
        locked = sorted(self.project_manager.dirty_docs)
        if not locked:
            return True
        lines = [f"• {os.path.basename(path)}: " + (f"changes kept in “{os.path.basename(recovery_path(path))}”"
                 if os.path.exists(recovery_path(path)) else "not saved to the file; highlights stay in the project")
                 for path in locked]
        reply = QMessageBox.warning(
            self, "Some PDFs could not be updated",
            "These files are open in another program or are read-only:\n\n" + "\n".join(lines)
            + "\n\nClose the other program and choose Cancel to save again, or close Papyrus anyway.",
            QMessageBox.StandardButton.Close | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        return reply == QMessageBox.StandardButton.Close

    def closeEvent(self, event):
        """Intercepts the window closing to check for unsaved changes, save session state, and clean up threads."""
        from PySide6.QtWidgets import QMessageBox
        from PySide6.QtCore import QSettings

        # 1. Check if there is anything actually waiting to be saved
        has_unsaved_changes = hasattr(self, 'project_manager') and bool(self.project_manager.dirty_docs)

        if has_unsaved_changes:
            # Pop up the native OS warning dialog
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                "You have unsaved changes in your project. Do you want to save before exiting?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save # Default button
            )

            if reply == QMessageBox.StandardButton.Save:
                # Attempt to save the project
                if hasattr(self, 'bus'):
                    self.bus.project_action_requested.emit(ProjectIntent.SAVE, ProjectPayload())
                    if hasattr(self, 'project_manager') and self.project_manager.dirty_docs:
                        self.project_manager.save_all_docs()
                if not self._confirm_close_with_locked_files():
                    event.ignore()
                    return
            elif reply == QMessageBox.StandardButton.Cancel:
                # User hit Cancel, abort the close sequence entirely!
                event.ignore()
                return
            # If Discard, we just skip the project save and proceed to shutdown.

        # 2. Explicitly save the last project path to the OS Registry so it re-opens on boot
        if hasattr(self, 'project_manager') and getattr(self.project_manager, 'project_filepath', None):
            settings = QSettings("PDFMultitool", "Workspace")
            settings.setValue("last_project_path", self.project_manager.project_filepath)
            settings.sync()

        # 3. Save the global UI layout session
        if hasattr(self, 'layout_manager'):
            self.layout_manager.save_current_session()
        self.settings.setValue("window_geometry", self.saveGeometry())

        # 4. Clean up background workers so the app doesn't leave ghost processes running in Task Manager
        if hasattr(self, 'autosave_timer') and self.autosave_timer.isActive():
            self.autosave_timer.stop()

        if hasattr(self, 'dock_manager') and self.dock_manager:
            self.dock_manager.shutdown_all()

        if getattr(self.core, "methodology_service", None) is not None:
            self.core.methodology_service.shutdown()
        if hasattr(self, 'process_registry') and self.process_registry:
            # Snapshot running runner threads before kill_all() clears the job lists,
            # then bound-wait each so no QThread is destroyed mid-run on exit.
            registry = self.process_registry
            jobs = list(registry.express_jobs) + list(registry.pending_queue)
            if registry.active_job:
                jobs.append(registry.active_job)
            runners = [job.runner for job in jobs if getattr(job, "runner", None)]
            registry.kill_all()
            for runner in runners:
                if runner.isRunning() and not runner.wait(3000):
                    runner.terminate()

        for name in ("install_manager", "capability_service", "source_relink_service", "example_project_service",
                     "source_evaluation_service"):
            if getattr(self.core, name, None) is not None:
                getattr(self.core, name).shutdown()
        if getattr(self.core, "project_app_service", None) is not None:
            self.core.project_app_service.lock.release()
        if hasattr(self, "_stall_monitor"):
            self._stall_monitor.stop()
        memory = getattr(self.core, "memory_manager_service", None)
        if memory is not None:
            memory.shutdown()   # unloads the models Papyrus loaded, before the provider stops
        if hasattr(self, 'shared_llm_manager'):
            self.shared_llm_manager.shutdown()

        if hasattr(self, 'viewer') and hasattr(self.viewer, 'worker') and self.viewer.worker:
            self.viewer.worker._is_running = False
            self.viewer.worker.quit()
            if not self.viewer.worker.wait(3000):
                self.viewer.worker.terminate()

        if hasattr(self, 'quick_note_popup') and self.quick_note_popup:
            try:
                self.quick_note_popup.close()
            except RuntimeError:
                pass

        event.accept()
    def _trigger_auto_ocr(self):
        self.ocr_banner.hide()
        self.dock_manager.spawn("ocrs")
    def toggle_tool_panel(self, tool_name, checked):
        self.dock_manager.toggle_by_menu_name(tool_name, checked)


def _workspace_ai_error(message: str) -> None:
    """Workspace AI tool failures go through the one notification channel."""
    from core.services.notifications import notify
    notify(f"Workspace AI tool: {message}", "error", key="workspace.ai_tools")
