import os
import re
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, 
                             QComboBox, QFrame, QTextEdit, QScrollArea, QSizePolicy)
from PySide6.QtCore import Qt, QTimer
from core.events.domains.document_events import DocumentEvent
from core.events.domains.project_events import ProjectEvent
from core.events.event_bus import EventBus
from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
from gui.docks.unified_research.tabs.base_tab import BaseTab
from gui.utils.document_helpers import active_pdf_paths
from gui.icons import with_icon

class CustomToolsTab(BaseTab):
    def __init__(self, app_context, parent=None):
        super().__init__(app_context, target_id="custom_tools_tab", parent=parent)
        self.dynamic_widgets = {}
        self.bus = app_context.bus
        self.bus.document_added.connect(self._on_document_list_changed)
        self.bus.pdf_removed.connect(self._on_document_list_changed)
        self.bus.pdf_renamed.connect(self._on_document_list_changed)
        self.bus.project_loaded.connect(self._on_project_loaded)
        self._build_ui()

    def _on_document_list_changed(self, event, payload):
        if event in {DocumentEvent.DOCUMENT_ADDED, DocumentEvent.PDF_REMOVED, DocumentEvent.PDF_RENAMED}:
            self._rebuild_current_form()

    def _on_project_loaded(self, event, payload):
        if event == ProjectEvent.LOADED:
            self._rebuild_current_form()

    def _rebuild_current_form(self):
        if hasattr(self, "combo_tools"):
            self._update_description()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(12)

        top_layout = QHBoxLayout()
        top_layout.addWidget(QLabel("<b>Run Tool:</b>"))
        self.combo_tools = QComboBox()
        self.btn_refresh = with_icon(QPushButton(""), "refresh")
        self.btn_refresh.setFixedSize(28, 28)
        self.btn_refresh.clicked.connect(self.refresh_tools)
        
        top_layout.addWidget(self.combo_tools, 1)
        top_layout.addWidget(self.btn_refresh)
        layout.addLayout(top_layout)
        
        self.lbl_desc = QLabel("<i>Select a tool to view its description.</i>")
        self.lbl_desc.setWordWrap(True)
        layout.addWidget(self.lbl_desc)

        self.param_frame = QFrame()
        self.param_frame.setStyleSheet(f"background-color: rgba(0,0,0,0.1); border: 1px solid {self.theme.get('border', '#444')}; border-radius: 6px;")
        self.param_layout = QVBoxLayout(self.param_frame)
        layout.addWidget(self.param_frame)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.console_container = QWidget()
        self.console_layout = QVBoxLayout(self.console_container)
        self.console_layout.setContentsMargins(0, 0, 0, 0)
        self.console_layout.addStretch() 
        self.scroll_area.setWidget(self.console_container)
        layout.addWidget(self.scroll_area, 1)

        self.btn_run = with_icon(QPushButton("Run Tool"), "play")
        self.btn_run.setFixedHeight(40)
        self.btn_run.clicked.connect(self._execute_tool)
        layout.addWidget(self.gate_run(self._needs, [self.btn_run]))
        layout.addWidget(self.btn_run)

        self.combo_tools.currentIndexChanged.connect(self._update_description)
        self.update_theme(self.theme)
        self.refresh_tools()

    def _needs(self):
        """The chosen tool's own steps decide: one without a model step runs without a model."""
        service = getattr(self.app_context, "capability_service", None)
        blueprints = getattr(self.blueprint_manager, "blueprints", None) or {}
        if service is None:
            return None
        return service.for_blueprint(blueprints.get(self.combo_tools.currentText()))

    def _update_description(self):
        self.run_gate.refresh()
        if not self.blueprint_manager: return
        tool_name = self.combo_tools.currentText()
        bp = self.blueprint_manager.blueprints.get(tool_name)
        if bp:
            self.lbl_desc.setText(f"<i>{bp.description}</i>" if bp.description else "<i>No description provided.</i>")
            self._build_dynamic_form(bp)

    def _build_dynamic_form(self, blueprint):
        while self.param_layout.count():
            item = self.param_layout.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        self.dynamic_widgets.clear()

        style = f"background-color: {self.theme.get('bg_input', '#2b2b2b')}; border: 1px solid {self.theme.get('border', '#444')}; padding: 4px;"

        inputs_to_render = blueprint.expected_inputs.copy() if blueprint.expected_inputs else []

        if not inputs_to_render:
            discovered_vars = set()
            for step in blueprint.steps:
                texts_to_check = [step.system_prompt, getattr(step, 'html_template', None)] + list(step.inputs.values())
                for txt in texts_to_check:
                    if isinstance(txt, str):
                        matches = re.findall(r'\{([a-zA-Z_][a-zA-Z0-9_]*)\}', txt)
                        discovered_vars.update(matches)
            
            system_vars = {'selected_model', 'item', 'workspace_data', 'context', 'rag_context', 'result'}
            custom_vars = discovered_vars - system_vars

            for var in custom_vars:
                inputs_to_render.append({
                    "key": var, 
                    "type": "doc_selector" if "doc" in var.lower() else "text_long", 
                    "label": var.replace('_', ' ').title()
                })

        if not inputs_to_render:
            self.param_layout.addWidget(QLabel("<i>No inputs required. Simply click run.</i>"))
            return

        for inp in inputs_to_render:
            inp_key = inp.get('key') or inp.get('name') or inp.get('id') or "unknown_input"
            inp_label = inp.get('label') or inp.get('description') or inp_key.replace('_', ' ').title()
            
            lbl = QLabel(f"<b>{inp_label}:</b> <span style='color:#888;'>(Variable: {{{inp_key}}})</span>")
            self.param_layout.addWidget(lbl)
            
            if inp.get('type') == 'doc_selector':
                cb = QComboBox()
                cb.setStyleSheet(style)
                pm = self.project_manager
                if pm:
                    for pdf in active_pdf_paths(pm): cb.addItem(os.path.basename(pdf), pdf)
                self.param_layout.addWidget(cb)
                self.dynamic_widgets[inp_key] = cb

            elif inp.get('type') == 'dropdown':
                cb = QComboBox()
                cb.setStyleSheet(style)
                cb.addItems(inp.get('options', []))
                self.param_layout.addWidget(cb)
                self.dynamic_widgets[inp_key] = cb

            else: 
                te = QTextEdit()
                te.setStyleSheet(style)
                te.setMaximumHeight(60)
                if 'default' in inp: te.setText(str(inp['default']))
                self.param_layout.addWidget(te)
                self.dynamic_widgets[inp_key] = te

    def refresh_tools(self):
        self.combo_tools.clear()
        if not self.blueprint_manager: return
        
        # Use the new Universal names
        core_tools = ["Chat - Universal Agent", "Brainstorm - Default", "Search Terms", "Master Outline", "Keyword Density Analyzer (Python)"]
        custom_tools = [k for k in self.blueprint_manager.blueprints.keys() if k not in core_tools]
        
        if custom_tools:
            self.combo_tools.addItems(custom_tools)
        else:
            self.combo_tools.addItem("No custom tools built yet.")

    def add_message_widget(self, widget):
        self.console_layout.insertWidget(self.console_layout.count() - 1, widget)
        QTimer.singleShot(50, lambda: self.scroll_area.verticalScrollBar().setValue(self.scroll_area.verticalScrollBar().maximum()))

    def _execute_tool(self):
        tool_name = self.combo_tools.currentText()
        if not self.blueprint_manager or tool_name not in self.blueprint_manager.blueprints: return
        blueprint = self.blueprint_manager.get_blueprint(tool_name, lambda: None)
        if not blueprint: return

        state_dict = {}
        for key, widget in self.dynamic_widgets.items():
            if isinstance(widget, QComboBox):
                state_dict[key] = widget.currentData() or widget.currentText()
                if "doc" in key.lower(): 
                    state_dict[f"{key}_name"] = os.path.basename(widget.currentData() or widget.currentText())
            elif isinstance(widget, QTextEdit):
                state_dict[key] = widget.toPlainText().strip()

        ui_target = blueprint.steps[-1].ui_target if blueprint.steps else "custom_tools_tab"
        
        msg = ChatMessageWidget(f"Running Tool: {tool_name}", theme=self.theme, is_user=True)
        msg.append_chunk("Data dispatched to pipeline...")
        
        if ui_target == "custom_tools_tab":
            self.add_message_widget(msg)
            
        self.send_to_pipeline(
            blueprint,
            state_dict,
            output_workspace=state_dict.get("output_workspace"),
        )

    def update_theme(self, theme):
        super().update_theme(theme)
        self.scroll_area.setStyleSheet("background: transparent;")
        
        style = f"background-color: {theme.get('bg_input', '#2b2b2b')}; border: 1px solid {theme.get('border', '#444')}; border-radius: 4px; padding: 4px;"
        
        self.combo_tools.setStyleSheet(style)
        self.btn_refresh.setStyleSheet(style)
        self.btn_run.setStyleSheet(f"background-color: {theme.get('accent', '#b366ff')}; font-weight: bold; color: white; border: none; border-radius: 4px;")
        
        for widget in self.dynamic_widgets.values():
            widget.setStyleSheet(style)
