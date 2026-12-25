# gui/components/main_toolbar.py
from PySide6.QtWidgets import QToolBar, QPushButton, QMenu, QWidget, QHBoxLayout, QLabel, QComboBox, QSizePolicy, QMessageBox, QInputDialog, QFileDialog
from PySide6.QtCore import Qt
from gui.managers.dialog_manager import exec_as_modal, get_for_widget
import webbrowser
from core.events.event_bus import EventBus
from core.events.domains.document_events import DocumentIntent, DocumentPayload
from core.events.domains.project_events import ProjectIntent, ProjectPayload
from core.events.domains.help_events import HelpIntent, HelpPayload
from gui.icons import split_symbol, with_icon, with_label, with_spec

class MainToolbar(QToolBar):
    def __init__(self, main_window):
        super().__init__("Main Toolbar", main_window)
        self.main_window = main_window
        self._ctx = getattr(main_window, "app_context", None)
        self.bus = EventBus.get_instance()
        self.setObjectName("MainToolbar")
        self.setMovable(False)
        self.setFloatable(False)
        self._named_buttons, self._theme_action = [], None

        self._build_ui()

    def _add_artifact_guide(self, menu):
        from gui.components.artifact_actions import bind_artifact_action
        menu.addAction("Intelligence Artifact Guide", self._show_artifact_guide)
        if self._ctx:
            bind_artifact_action(self._ctx, self, "intelligence.show_guide", "Intelligence Artifact Guide",
                                 self._show_artifact_guide, "menu:help")

    def _show_artifact_guide(self):
        self.bus.help_action_requested.emit(HelpIntent.SHOW_TOPIC, HelpPayload(topic_id="core.intelligence.artifacts"))

    def _build_ui(self):
        mw = self.main_window # Shorthand
        
        # 1. Feedback
        self.btn_feedback = QPushButton()
        self._icon_button(self.btn_feedback, "chat", "Feedback")
        self.btn_feedback.clicked.connect(lambda: webbrowser.open("https://docs.google.com/forms/d/e/1FAIpQLSfm3W0Z-79jSJ1uuUgiUoi2CXMkyxLM3S3jyEw931aIDNDFag/viewform?usp=publish-editor"))
        self.addWidget(self.btn_feedback)

        # 2. Project Menu
        self.btn_project = QPushButton()
        self._icon_button(self.btn_project, "folder", "Project")
        project_menu = QMenu(self)
        with_icon(project_menu.addAction("New Project...", self._trigger_new_project), "document")
        with_icon(project_menu.addAction("Open Project...", self._trigger_open_project), "folder_open")
        with_icon(project_menu.addAction("Save Project As...", self._trigger_save_as), "save")
        project_menu.addSeparator()
        with_icon(project_menu.addAction("Add PDF to Project...", self._trigger_add_pdf), "add")
        project_menu.addAction("Locate Missing Files...", self._open_missing_files)
        with_icon(project_menu.addAction("Export LLM Log..."), "shield").triggered.connect(self._trigger_export_log)
        self.btn_project.setMenu(project_menu)
        self.addWidget(self.btn_project)

        # 3. Save Button
        mw.btn_save = with_icon(QPushButton(""), "save")
        mw.btn_save.setToolTip("Save Project")
        # Fixed the lambda so it actually executes the save method
        mw.btn_save.clicked.connect(lambda: self.bus.project_action_requested.emit(ProjectIntent.SAVE, ProjectPayload()))
        self.addWidget(mw.btn_save)

        # Spacer 1
        spacer1 = QWidget()
        spacer1.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.addWidget(spacer1)

        # 4. Core Spawners
        self.btn_workspaces = self._make_spawner("Workspace", "board", "workspaces")
        self.addWidget(self.btn_workspaces)
        self.addWidget(self._make_spawner("Data Dock", "data", "data_dock"))
        self.btn_research = self._make_spawner("Research Assistant", "microscope", "research")
        self.addWidget(self.btn_research)
        self.btn_essays = self._make_spawner("Writing", "write", "essays")
        self.addWidget(self.btn_essays)
        self.addWidget(self._make_spawner("Slideshow Maker", "chart", "slides"))

        # 5. Dropdown Spawner
        self.btn_other_tools = with_icon(QPushButton("Other Tools"), "add")
        self.btn_other_tools.setAccessibleName("Other Tools")
        self.btn_other_tools.setToolTip("Notes, Intelligence, To-do, Citations and more")
        self._named_buttons.append(self.btn_other_tools)
        other_menu = QMenu(self)
        with_icon(other_menu.addAction("Source Viewer"), "document").triggered.connect(lambda c=False: mw.show_source_viewer())
        other_menu.addSeparator()
        with_icon(other_menu.addAction("Notes List"), "note").triggered.connect(lambda c=False: self._spawn_dock("notes"))
        with_icon(other_menu.addAction("Intelligence"), "brain").triggered.connect(lambda c=False: self._spawn_dock("intelligence"))
        with_icon(other_menu.addAction("To-do"), "todo_done").triggered.connect(lambda c=False: self._spawn_dock("todo"))
        with_icon(other_menu.addAction("Scratchpad"), "write").triggered.connect(lambda c=False: self._spawn_dock("scratchpads"))
        with_icon(other_menu.addAction("Dictionary"), "book").triggered.connect(lambda c=False: self._spawn_dock("dicts"))
        with_icon(other_menu.addAction("Citations"), "books").triggered.connect(lambda c=False: self._spawn_dock("citations"))
        with_icon(other_menu.addAction("OCR Scanner"), "eye").triggered.connect(lambda c=False: self._spawn_dock("ocrs"))
        with_icon(other_menu.addAction("Audio (TTS)"), "speaker").triggered.connect(lambda c=False: self._spawn_dock("audios"))

        # Plugin-contributed docks
        registry = getattr(self._ctx, "plugin_extension_registry", None) if self._ctx else None
        if registry:
            plugin_docks = registry.get_extra_docks()
            if plugin_docks:
                other_menu.addSeparator()
                for spec in plugin_docks:
                    did = spec.id
                    with_icon(with_label(other_menu.addAction(""), spec.menu_name),
                              spec.icon or split_symbol(spec.menu_name)[0]).triggered.connect(
                        lambda c=False, d=did: self._spawn_dock(d)
                    )

        self.btn_other_tools.setMenu(other_menu)
        self.addWidget(self.btn_other_tools)

        # Spacer 2
        spacer2 = QWidget()
        spacer2.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.addWidget(spacer2)

        # 6. Right-side Tools
        if hasattr(mw, 'process_monitor'):
            mw.process_monitor.setMaximumHeight(30)
            self.addWidget(mw.process_monitor)

        self.btn_tag_manager = QPushButton()
        self._icon_button(self.btn_tag_manager, "tag", "Tag Manager")
        self.btn_tag_manager.clicked.connect(mw._open_tag_manager)
        self.addWidget(self.btn_tag_manager)

        self.btn_prompt_editor = QPushButton()
        self._icon_button(self.btn_prompt_editor, "brain", "Prompt Editor")
        self.btn_prompt_editor.clicked.connect(mw._open_prompt_editor)
        self.addWidget(self.btn_prompt_editor)

        self.btn_settings = QPushButton()
        self._icon_button(self.btn_settings, "settings", "Settings")
        self.btn_settings.clicked.connect(mw._open_settings)
        self.addWidget(self.btn_settings)

        # Help Menu
        self.btn_help = QPushButton()
        self._icon_button(self.btn_help, "help", "Help")
        self.btn_help.setToolTip("Research Walkthrough, Help Center, tutorials, and What's This? mode")
        _bus = mw.bus
        help_menu = QMenu(self)
        wt_action = with_icon(help_menu.addAction(
            "Research Walkthrough (Recommended)",
            lambda: _bus.help_action_requested.emit(HelpIntent.SHOW_WALKTHROUGH, HelpPayload()),
        ), "compass")
        font = wt_action.font()
        font.setBold(True)
        wt_action.setFont(font)
        help_menu.addSeparator()
        with_icon(help_menu.addAction("Help Center", lambda: _bus.help_action_requested.emit(HelpIntent.SHOW_CENTER, HelpPayload())), "book")
        self._add_artifact_guide(help_menu)
        with_icon(help_menu.addAction(
            "Interactive Tutorials",
            lambda: _bus.help_action_requested.emit(
                HelpIntent.SHOW_CENTER, HelpPayload(data={"tab": "tutorials"})
            ),
        ), "graduation")
        help_menu.addSeparator()
        with_icon(help_menu.addAction("What's This?  (Shift+F1)", lambda: _bus.help_action_requested.emit(HelpIntent.SHOW_WHATS_THIS, HelpPayload())), "help")
        help_menu.addSeparator()
        with_icon(help_menu.addAction("Reset Tutorial Progress", lambda: _bus.help_action_requested.emit(HelpIntent.RESET_PROGRESS, HelpPayload())), "refresh")
        help_menu.addSeparator()
        from gui.components.dialogs.about_dialog import open_about, open_diagnostics
        with_icon(help_menu.addAction("Export Diagnostics…", lambda: open_diagnostics(mw.app_context, mw)), "download")
        with_icon(help_menu.addAction("About Papyrus", lambda: open_about(mw.app_context, mw)), "info")
        self.btn_help.setMenu(help_menu)
        self.addWidget(self.btn_help)

        # Layouts Menu
        self.btn_layouts = QPushButton()
        self._icon_button(self.btn_layouts, "window", "Window Layouts")
        layout_menu = QMenu(self)
        with_icon(layout_menu.addAction("Set Current as Default Layout", self._prompt_save_default), "focus")
        with_icon(layout_menu.addAction("Save as Custom Template...", self._prompt_save_template), "save")
        
        # Switched these to self instead of mw so the local helpers can rebuild them
        self.custom_layouts_menu = with_icon(layout_menu.addMenu("Load Custom Template"), "folder")
        self.delete_layouts_menu = with_icon(layout_menu.addMenu("Delete Custom Template"), "delete")
        with_icon(layout_menu.addAction("Reset to Default Sane Layout", mw.layout_manager.apply_startup_layout), "refresh")
        
        self.btn_layouts.setMenu(layout_menu)
        self.addWidget(self.btn_layouts)
        self._refresh_layout_templates_menu()

        # Plugins Menu
        self._build_plugins_menu()

        # Theme Selector
        theme_widget = QWidget()
        theme_layout = QHBoxLayout(theme_widget)
        theme_layout.setContentsMargins(5, 0, 5, 0)
        theme_layout.addWidget(QLabel("Theme:"))

        self.theme_selector = QComboBox()
        self._refresh_theme_selector()
        self.theme_selector.currentTextChanged.connect(mw._on_theme_changed)
        theme_layout.addWidget(self.theme_selector)

        self.btn_manage_themes = with_icon(QPushButton(""), "palette")
        self.btn_manage_themes.setToolTip("Manage Themes — create, edit, delete custom themes")
        self.btn_manage_themes.setFixedWidth(36)
        self.btn_manage_themes.clicked.connect(mw.open_theme_manager)
        theme_layout.addWidget(self.btn_manage_themes)

        self._theme_action = self.addWidget(theme_widget)

        # Refresh selector when active theme switches OR when theme list changes
        mw.theme_manager.theme_changed.connect(self._on_theme_manager_changed)
        mw.theme_manager.themes_list_changed.connect(self._refresh_theme_selector)

        # Full Screen
        mw.btn_fullscreen = QPushButton()
        self._icon_button(mw.btn_fullscreen, "fullscreen", "Full Screen")
        mw.btn_fullscreen.clicked.connect(mw.toggle_full_screen)
        self.addWidget(mw.btn_fullscreen)

        self._inject_plugin_buttons()

    def _build_plugins_menu(self) -> None:
        mw = self.main_window
        core = getattr(mw, "core", None)
        loaded = getattr(core, "_loaded_plugins", [])
        registry = getattr(self._ctx, "plugin_extension_registry", None) if self._ctx else None

        plugin_menu_items = []
        if registry:
            for spec in sorted(registry.get_menu_items("Plugins"), key=lambda s: s.position):
                plugin_menu_items.append(spec)

        settings_plugins = [(p, api) for p, api in loaded if getattr(p, "settings_schema", None)]

        self.btn_plugins = QPushButton()
        self._icon_button(self.btn_plugins, "plug", "Plugins")
        plugin_menu = QMenu(self)

        # Always show Plugin Manager even when no plugins are loaded
        with_icon(plugin_menu.addAction("Plugin Manager…"), "plug").triggered.connect(self._open_plugin_manager)
        plugin_menu.addSeparator()

        if not loaded:
            plugin_menu.addAction("No plugins loaded").setEnabled(False)
        else:
            for plugin, api in loaded:
                label = f"{getattr(plugin, 'name', plugin.plugin_id)} v{getattr(plugin, 'version', '?')}"
                if getattr(plugin, "requires_internet", False):
                    label = f"[internet] {label}"
                action = plugin_menu.addAction(label)
                action.setEnabled(False)

        if settings_plugins:
            plugin_menu.addSeparator()
            for plugin, api in settings_plugins:
                name = getattr(plugin, "name", plugin.plugin_id)
                with_icon(plugin_menu.addAction(f"Settings: {name}"), "settings").triggered.connect(
                    lambda checked=False, p=plugin, a=api: self._open_plugin_settings(p, a)
                )

        if plugin_menu_items:
            plugin_menu.addSeparator()
            for spec in plugin_menu_items:
                if spec.separator_before:
                    plugin_menu.addSeparator()
                action = with_spec(plugin_menu.addAction(""), spec)
                if spec.callback:
                    action.triggered.connect(spec.callback)

        self.btn_plugins.setMenu(plugin_menu)
        self.addWidget(self.btn_plugins)

    def _refresh_theme_selector(self) -> None:
        """Rebuild the theme dropdown from the current ThemeManager state."""
        mw = self.main_window
        tm = getattr(mw, "theme_manager", None)
        if tm is None:
            return
        self.theme_selector.blockSignals(True)
        current = getattr(tm, "current_theme_name", "")
        self.theme_selector.clear()
        self.theme_selector.addItems(tm.get_available_themes())
        if current:
            idx = self.theme_selector.findText(current)
            if idx >= 0:
                self.theme_selector.setCurrentIndex(idx)
        self.theme_selector.blockSignals(False)

    def _on_theme_manager_changed(self, theme: dict) -> None:
        """Called when ThemeManager.theme_changed fires — keeps selector in sync."""
        mw = self.main_window
        tm = getattr(mw, "theme_manager", None)
        if tm is None:
            return
        # Refresh list (plugin themes may have been added/removed)
        self._refresh_theme_selector()

    def _open_plugin_manager(self) -> None:
        from gui.components.plugin_manager_dialog import PluginManagerDialog
        core = getattr(self.main_window, "core", None)
        dlg = PluginManagerDialog(core, parent=self.main_window)
        theme = getattr(
            getattr(self.main_window, "theme_manager", None), "get_theme", lambda: {}
        )()
        if theme and hasattr(dlg, "update_theme"):
            dlg.update_theme(theme)
        dm = get_for_widget(self)
        if dm is not None:
            dm.show_instance(dlg, key="plugin_manager")
        else:
            exec_as_modal(dlg)

    def _open_plugin_settings(self, plugin, api) -> None:
        from PySide6.QtWidgets import (
            QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout,
        )
        from gui.components.plugin_widgets import PluginForm
        schema = getattr(plugin, "settings_schema", [])
        dlg = QDialog(self.main_window)
        dlg.setWindowTitle(f"Settings — {getattr(plugin, 'name', plugin.plugin_id)}")
        layout = QVBoxLayout(dlg)
        tm = getattr(self._ctx, 'theme_manager', None) or getattr(self.main_window, 'theme_manager', None)
        form = PluginForm(schema, theme=tm.get_theme() if tm else {})
        form.set_values({k: api.config.get(k) for field in schema for k in [field["key"]] if api.config.get(k) is not None})
        layout.addWidget(form)
        network_box = self._add_plugin_network_setting(
            plugin, layout, QCheckBox, QLabel
        )
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)

        def _save_and_accept():
            if not self._save_plugin_network_setting(dlg, plugin, network_box):
                return
            try:
                api.config.set_many(form.get_values())
            except (OSError, ValueError, TypeError):
                api.notify("Plugin settings could not be saved.", "error", key="settings.save_failed")
                return
            callback = getattr(plugin, "on_settings_changed", None)
            if callable(callback):
                callback()
            dlg.accept()

        buttons.accepted.connect(_save_and_accept)
        dm2 = get_for_widget(self)
        if dm2:
            dm2.show_instance(dlg)
        else:
            exec_as_modal(dlg)

    def _add_plugin_network_setting(self, plugin, layout, checkbox_cls, label_cls):
        service = getattr(
            getattr(self.main_window, "core", None),
            "network_access_service",
            None,
        )
        if not getattr(plugin, "requires_internet", False) or service is None:
            return None
        checkbox = checkbox_cls("Allow this plugin to access the internet")
        checkbox.setChecked(service.is_granted(plugin.plugin_id))
        layout.addWidget(checkbox)
        hosts = ", ".join(getattr(plugin, "network_hosts", []) or [])
        destination = hosts or "public HTTPS hosts entered explicitly by you"
        hint = label_cls(f"Allowed destinations: {destination}")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return checkbox

    def _save_plugin_network_setting(self, parent, plugin, checkbox) -> bool:
        if checkbox is None:
            return True
        core = self.main_window.core
        service = core.network_access_service
        desired = checkbox.isChecked()
        if desired == service.is_granted(plugin.plugin_id):
            return True
        from gui.components.plugin_network_access import set_plugin_network_permission
        return set_plugin_network_permission(
            parent,
            core,
            plugin.plugin_id,
            getattr(plugin, "network_hosts", []),
            desired,
        )

    def _inject_plugin_buttons(self) -> None:
        """Inject MainToolbarButtonSpec entries registered by plugins."""
        registry = getattr(self._ctx, "plugin_extension_registry", None) if self._ctx else None
        if not registry:
            return
        for position in ("left", "center", "right"):
            for spec in sorted(registry.get_main_toolbar_buttons(position), key=lambda s: s.priority):
                btn = with_spec(QPushButton(), spec)
                btn.setToolTip(spec.tooltip)
                if spec.callback:
                    btn.clicked.connect(spec.callback)
                if getattr(spec, "plugin_id", ""):
                    btn.setProperty("papyrus_plugin_id", spec.plugin_id)
                self.addWidget(btn)

    # ==========================================
    # --- DECOUPLED EVENT BUS HANDLERS ---
    # ==========================================

    def _trigger_new_project(self):
        path, _ = QFileDialog.getSaveFileName(self, "Create New Project", "", "PDF Project (*.pdfproj)")
        if path: self.bus.project_action_requested.emit(ProjectIntent.CREATE, ProjectPayload(path=path))

    def _trigger_open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Project", "", "PDF Project (*.pdfproj);;All Files (*)")
        if path: self.bus.project_action_requested.emit(ProjectIntent.LOAD, ProjectPayload(path=path))

    def _trigger_save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save Project As", "", "PDF Project (*.pdfproj)")
        if path: self.bus.project_action_requested.emit(ProjectIntent.SAVE_AS, ProjectPayload(new_path=path))
        
    def _trigger_add_pdf(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Add PDFs",
            "",
            "Sources (*.pdf *.mp4 *.mov *.mkv *.webm *.avi *.m4v);;PDF Files (*.pdf);;Video Files (*.mp4 *.mov *.mkv *.webm *.avi *.m4v)",
        )
        if paths:
            from gui.components.dialogs.processing_import_dialog import ProcessingImportDialog
            from gui.managers.dialog_manager import exec_as_modal
            policy = getattr(self._ctx, "processing_policy_service", None) if self._ctx else None
            default = (
                policy.get_project_settings().get("default_processing_mode", "balanced")
                if policy else "balanced"
            )
            dialog = ProcessingImportDialog(default, self, app_context=self._ctx, paths=paths)
            if exec_as_modal(dialog):
                self.bus.document_action_requested.emit(
                    DocumentIntent.ADD_FILES,
                    DocumentPayload(paths=paths, context={"processing_selection": dialog.selection()}),
                )

    def _open_missing_files(self):
        from gui.components.dialogs.missing_files_dialog import open_missing_files
        open_missing_files(self._ctx, self.main_window)

    def _trigger_export_log(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export LLM Log", "LLM_Log.pdf", "PDF Documents (*.pdf)")
        if path: self.bus.project_action_requested.emit(ProjectIntent.EXPORT_LOG, ProjectPayload(path=path))

    def _prompt_save_default(self):
        if hasattr(self.main_window, 'layout_manager'):
            self.main_window.layout_manager.save_current_as_default()
            QMessageBox.information(self, "Default Set", "This layout is now your permanent default!", QMessageBox.StandardButton.Ok)

    def _prompt_save_template(self):
        name, ok = QInputDialog.getText(self, "Save Layout Template", "Enter a name for this layout:")
        if ok and name.strip() and hasattr(self.main_window, 'layout_manager'):
            self.main_window.layout_manager.save_template(name)
            self._refresh_layout_templates_menu()
            QMessageBox.information(self, "Saved", f"Layout '{name}' saved successfully!", QMessageBox.StandardButton.Ok)

    def _prompt_delete_template(self, name):
        reply = QMessageBox.question(self, "Delete Layout", f"Delete the layout '{name}'?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes and hasattr(self.main_window, 'layout_manager'):
            self.main_window.layout_manager.delete_template(name)
            self._refresh_layout_templates_menu()

    def _refresh_layout_templates_menu(self):
        """Rebuilds the dynamic layout menu."""
        if not hasattr(self, 'custom_layouts_menu'): return
        
        self.custom_layouts_menu.clear()
        self.delete_layouts_menu.clear()
        
        if not hasattr(self.main_window, 'layout_manager'): return
        keys = self.main_window.layout_manager.get_template_names()
        
        if not keys:
            self.custom_layouts_menu.addAction("No custom templates saved").setEnabled(False)
            self.delete_layouts_menu.addAction("No custom templates saved").setEnabled(False)
            return
            
        for key in keys:
            load_action = self.custom_layouts_menu.addAction(key)
            load_action.triggered.connect(lambda checked=False, k=key: self.main_window.layout_manager.load_template(k))
            
            delete_action = self.delete_layouts_menu.addAction(f"Delete '{key}'")
            delete_action.triggered.connect(lambda checked=False, k=key: self._prompt_delete_template(k))


    # ==========================================
    # --- ANIMATION & HOVER LOGIC ---
    # ==========================================

    def _spawn_dock(self, dock_id: str):
        dm = getattr(self._ctx, 'dock_manager', None)
        if dm:
            dm.spawn(dock_id)

    def _make_spawner(self, text, icon_name, dock_id):
        btn = with_icon(QPushButton(text), icon_name)
        btn.setAccessibleName(text)
        btn.setToolTip(f"Open {text}")
        self._named_buttons.append(btn)
        btn.clicked.connect(lambda checked=False: self._spawn_dock(dock_id))
        return btn

    @staticmethod
    def _icon_button(button, icon, label):
        """An icon with its name in the tooltip and for screen readers. It never changes size."""
        with_icon(button, icon, "")
        button.setAccessibleName(label)
        button.setToolTip(label)

    def _row_width(self) -> int:
        margins, gap = self.layout().contentsMargins(), max(0, self.layout().spacing())
        widgets = [w for w in (self.widgetForAction(a) for a in self.actions() if a.isVisible()) if w is not None]
        return margins.left() + margins.right() + sum(w.sizeHint().width() + gap for w in widgets)

    def fit_width(self) -> None:
        """Names give way to icons, then the theme list hides, so no button leaves a narrow window.

        Themes stay reachable in Settings. Below that Qt shows its own "more" arrow.
        """
        self._set_compact(names=True, theme=True)
        if self._row_width() > self.width():
            self._set_compact(names=False, theme=True)
        if self._row_width() > self.width():
            self._set_compact(names=False, theme=False)

    def _set_compact(self, *, names: bool, theme: bool) -> None:
        for button in self._named_buttons:
            button.setText(button.accessibleName() if names else "")
        self._theme_action.setVisible(theme)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._theme_action is not None:
            self.fit_width()
