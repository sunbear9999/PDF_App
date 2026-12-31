# gui/docks/brainstorm_tab.py
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton, QScrollArea, QFrame, QSizePolicy, QComboBox, QLabel
from PySide6.QtCore import Qt, QTimer
from gui.docks.unified_research.components.chat_streamer import ChatMessageWidget
from gui.docks.unified_research.components.dynamic_inputs import DynamicInputWidget
from gui.docks.unified_research.tabs.base_tab import BaseTab

class BrainstormTab(BaseTab):
    def __init__(self, app_context, parent=None):
        super().__init__(app_context, target_id="brainstorm_dock", parent=parent)
        self.active_blueprint = None
        self._build_ui()
        self._load_blueprint()
        self._load_plugin_context_contributors()
        QTimer.singleShot(100, self, self.safe_load_history)  # Inherited from BaseTab

    def _load_blueprint(self):
        # Dynamically load blueprint based on user's selected Strictness level
        mode_key = self.combo_mode.currentData()
        self.methodology_bar.set_mode(strict=mode_key == "Brainstorm System - RAG Only",
                                      needs_evidence=mode_key != "Brainstorm System - Default")
        
        from core.engine.default_blueprints import DefaultBlueprints
        key_name = f"Brainstorm - {mode_key}"
        self.active_blueprint = self.blueprint_manager.get_blueprint(
            key_name,
            lambda: DefaultBlueprints.get_brainstorm_blueprint(self.prompt_manager, prompt_key=mode_key)
        )
        if key_name not in getattr(self.blueprint_manager, "blueprints", {}):
            setattr(self.active_blueprint, "_registry_id", "Brainstorming")
            setattr(self.active_blueprint, "_registry_label", "Brainstorming")

        while self.dynamic_options_layout.count():
            item = self.dynamic_options_layout.takeAt(0)
            if item.widget(): item.widget().deleteLater()

        self.dynamic_inputs = DynamicInputWidget(self.active_blueprint.expected_inputs, self.theme, self.project_manager)
        self.dynamic_options_layout.addWidget(self.dynamic_inputs)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        # Top Bar: Mode Selector
        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("<b>Strategy Mode:</b>"))
        self.combo_mode = QComboBox()
        self.combo_mode.addItem("Creative Synthesis (Default)", "Brainstorm System - Default")
        self.combo_mode.addItem("RAG + Creative Expansion", "Brainstorm System - RAG Enabled")
        self.combo_mode.addItem("Strict Document Evidence Only", "Brainstorm System - RAG Only")
        self.combo_mode.currentIndexChanged.connect(self._load_blueprint)
        top_bar.addWidget(self.combo_mode)
        
        self.dynamic_options_layout = QHBoxLayout()
        top_bar.addLayout(self.dynamic_options_layout)
        top_bar.addStretch()
        layout.addLayout(top_bar)
        from gui.components.methodology.brainstorm_bar import MethodologyBar
        self.methodology_bar = MethodologyBar(self.app_context, self)
        layout.addWidget(self.methodology_bar)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_container) # BaseTab routing targets this layout
        self.chat_layout.setContentsMargins(0, 0, 0, 0)
        self.chat_layout.setSpacing(0)
        self.chat_layout.addStretch()
        self.scroll_area.setWidget(self.chat_container)
        layout.addWidget(self.scroll_area, 1)

        self.input_wrapper = QFrame()
        self.input_wrapper.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.input_wrapper.setMinimumHeight(70)
        input_layout = QHBoxLayout(self.input_wrapper)
        input_layout.setContentsMargins(8, 8, 8, 8)

        self.input_field = QTextEdit()
        self.input_field.setPlaceholderText("Describe your thesis or ideas you want to explore...")
        self.input_field.setMaximumHeight(50)
        input_layout.addWidget(self.input_field)

        # Built-in history context contributor
        from gui.docks.unified_research.components.tab_context import ChatHistoryContextWidget
        self._history_widget = ChatHistoryContextWidget(
            self.project_manager, self.target_id, self.theme, parent=self
        )
        self.register_context_contributor(self._history_widget)
        input_layout.addWidget(self._history_widget)

        self.btn_send = QPushButton("Send")
        self.btn_send.setFixedSize(60, 40)
        self.btn_send.clicked.connect(self._send_message)
        input_layout.addWidget(self.btn_send)

        layout.addWidget(self.gate_run("ai.brainstorm", [self.btn_send, self.input_field]))
        layout.addWidget(self.input_wrapper)

    def _send_message(self):
        text = self.input_field.toPlainText().strip()
        if not text or not self.active_blueprint:
            return
        self.input_field.clear()

        dynamic_state = self.dynamic_inputs.get_values()
        context_state = self._gather_context_state()  # history widget + plugin contributors

        if self.project_manager:
            self.project_manager.save_chat_message(self.target_id, "user", text, "text")

        user_msg = ChatMessageWidget("You", theme=self.theme, is_user=True)
        user_msg.append_chunk(text)
        self.receive_ai_widget(user_msg)  # Inherited from BaseTab

        initial_state = {
            "query": text,
            "context": "",
            **context_state,
            **dynamic_state,
        }

        self._active_stream_widget = None
        blueprint = self.active_blueprint
        if self.methodology_bar.grounded():
            blueprint = self._grounded_blueprint()
            initial_state.update(self.methodology_bar.pipeline_state())
        self.send_to_pipeline(blueprint, initial_state)

    def _grounded_blueprint(self):
        """Research planning from the methods books (core/engine/blueprints/methodology_brainstorm.py)."""
        from core.engine.blueprints.methodology_brainstorm import BLUEPRINT_ID, get_methodology_brainstorm_blueprint
        return self.blueprint_manager.get_blueprint(
            BLUEPRINT_ID, lambda: get_methodology_brainstorm_blueprint(self.prompt_manager, ui_target=self.target_id))

    def update_theme(self, theme):
        super().update_theme(theme)
        self.scroll_area.setStyleSheet("background: transparent;")
        self.combo_mode.setStyleSheet(f"background-color: {theme.get('bg_input', '#2b2b2b')}; border: 1px solid {theme.get('border', '#444')}; border-radius: 4px; padding: 4px;")
        self.input_wrapper.setStyleSheet(f"background-color: {theme.get('bg_input', '#2b2b2b')}; border: 1px solid {theme.get('border', '#444')}; border-radius: 8px;")
        self.input_field.setStyleSheet("background-color: transparent; color: {0}; border: none;".format(theme.get('text_main', '#fff')))
        self.btn_send.setStyleSheet(f"background-color: {theme.get('accent', '#b366ff')}; font-weight: bold; color: white; border: none; border-radius: 6px;")
        self.methodology_bar.update_theme(theme)
        if hasattr(self, '_history_widget'):
            self._history_widget.apply_theme(theme)
