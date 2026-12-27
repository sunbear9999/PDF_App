import os
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QTextEdit, QPushButton, QLabel,
                             QComboBox, QHBoxLayout, QCheckBox, QSpinBox, QMessageBox,
                             QScrollArea, QFrame)
from core.events.event_bus import EventBus
from core.pdf_utils import extract_filtered_blocks
from core.utils.text_utils import sanitize_extracted_text
from core.events.domains.tool_events import TTSIntent, TTSPayload, TTSStatus, TTSStatusPayload
from gui.components.capability_gate import CapabilityGate
from gui.icons import with_icon


class TTSTab(QWidget):
    def __init__(self, parent=None, app_context=None):
        super().__init__(parent)
        self._ctx = app_context
        self.bus = EventBus.get_instance()
        self.theme = None
        self.voice_mapping = {}
        self._current_path: str = ""
        self._page_count: int = 9999

        self._build_ui()

        # --- Event Listeners ---
        self.bus.tts_status_updated.connect(self._handle_status_update)
        self.bus.pdf_switched.connect(self._on_pdf_switched)

        # Ask the service for available voices on boot
        self._fetch_voices()

    def _fetch_voices(self):
        self.bus.tts_action_requested.emit(TTSIntent.FETCH_VOICES, TTSPayload())

    def _build_ui(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        self.tab_scroll_area = QScrollArea(self)
        self.tab_scroll_area.setWidgetResizable(True)
        self.tab_scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        self.content_widget = QWidget()
        layout = QVBoxLayout(self.content_widget)

        self.instructions = QLabel("1. Extract Text from PDF:")
        layout.addWidget(self.instructions)

        # --- Extraction Controls ---
        extract_layout = QVBoxLayout()
        extract_row_1 = QHBoxLayout()
        extract_row_2 = QHBoxLayout()

        extract_row_1.addWidget(QLabel("Pages:"))
        self.spin_start = QSpinBox()
        self.spin_start.setMinimum(1)

        self.spin_end = QSpinBox()
        self.spin_end.setMinimum(1)
        self.spin_end.setMaximum(9999)

        extract_row_1.addWidget(self.spin_start)
        extract_row_1.addWidget(QLabel("to"))
        extract_row_1.addWidget(self.spin_end)

        self.chk_ignore = QCheckBox("Ignore Headers/Footers")
        self.chk_ignore.setChecked(True)
        extract_row_2.addWidget(self.chk_ignore)
        extract_row_2.addStretch()

        self.btn_fetch = with_icon(QPushButton("Pull Text"), "download")
        self.btn_fetch.clicked.connect(self.pull_text)
        extract_row_1.addWidget(self.btn_fetch)

        extract_row_1.addStretch()

        extract_layout.addLayout(extract_row_1)
        extract_layout.addLayout(extract_row_2)
        layout.addLayout(extract_layout)

        # --- Text Editor ---
        self.text_editor = QTextEdit()
        self.text_editor.setPlaceholderText("Extracted text will appear here. Edit it before generating audio...")
        layout.addWidget(self.text_editor)

        # --- TTS Options ---
        opts_layout = QVBoxLayout()
        opts_row_1 = QHBoxLayout()
        opts_row_2 = QHBoxLayout()

        self.voice_combo = QComboBox()
        opts_row_1.addWidget(QLabel("Voice:"))
        opts_row_1.addWidget(self.voice_combo)
        opts_row_1.addStretch()

        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["1.0x (Normal)", "1.2x (Fast)", "1.5x (Very Fast)"])
        opts_row_2.addWidget(QLabel("Speed:"))
        opts_row_2.addWidget(self.speed_combo)
        opts_row_2.addStretch()

        opts_layout.addLayout(opts_row_1)
        opts_layout.addLayout(opts_row_2)
        layout.addLayout(opts_layout)

        # --- Status & Actions ---
        self.status_lbl = QLabel("Ready")
        layout.addWidget(self.status_lbl)

        self.btn_generate = with_icon(QPushButton("Generate & Save Audio"), "play")
        self.btn_generate.clicked.connect(self.request_generation)
        layout.addWidget(self.btn_generate)
        self.run_gate = CapabilityGate(self._ctx, "reading.aloud", [self.btn_generate], self,
                                       on_change=self._fetch_voices)
        layout.addWidget(self.run_gate.notice)

        self.tab_scroll_area.setWidget(self.content_widget)
        outer_layout.addWidget(self.tab_scroll_area)

    def update_theme(self, theme):
        self.theme = theme
        self.setStyleSheet(f"TTSTab {{ background-color: {theme['bg_main']}; color: {theme['text_main']}; }}")
        self.tab_scroll_area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.tab_scroll_area.viewport().setStyleSheet("background: transparent;")
        self.content_widget.setStyleSheet(f"QWidget {{ background-color: {theme['bg_main']}; color: {theme['text_main']}; }}")

        input_style = f"background-color: {theme['bg_input']}; color: {theme['text_main']}; border: 1px solid {theme['border']}; border-radius: 4px; padding: 4px;"
        self.text_editor.setStyleSheet(input_style)
        self.spin_start.setStyleSheet(input_style)
        self.spin_end.setStyleSheet(input_style)
        self.voice_combo.setStyleSheet(input_style)
        self.speed_combo.setStyleSheet(input_style)

        self.instructions.setStyleSheet(f"color: {theme['text_main']}; font-weight: bold; background: transparent;")
        self.chk_ignore.setStyleSheet(f"color: {theme['text_main']}; font-weight: bold; background: transparent;")

        self.btn_fetch.setStyleSheet(f"""
            QPushButton {{ background-color: {theme['bg_panel']}; color: {theme['text_main']}; padding: 6px; border: 1px solid {theme['border']}; border-radius: 4px; font-weight: bold; }}
            QPushButton:hover {{ background-color: {theme['accent_hover']}; color: white; border: none; }}
        """)

        self.btn_generate.setStyleSheet(f"""
            QPushButton {{ background-color: {theme['accent']}; padding: 10px; font-weight: bold; font-size: 14px; margin-top: 5px; color: #ffffff; border-radius: 4px; border: none; }}
            QPushButton:hover {{ background-color: {theme['accent_hover']}; }}
            QPushButton:disabled {{ background-color: {theme['bg_input']}; color: {theme['text_muted']}; }}
        """)

        if self.status_lbl.text() == "Ready":
            self.status_lbl.setStyleSheet(f"color: {theme['text_muted']}; margin-top: 5px; font-weight: bold; background: transparent;")

    def _on_pdf_switched(self, event, payload):
        path = payload.path if hasattr(payload, 'path') else None
        if path:
            self._current_path = path
        doc = getattr(payload, 'doc', None)
        if doc is None and hasattr(payload, 'path') and payload.path:
            import fitz
            try:
                with fitz.open(payload.path) as doc:
                    self._page_count = len(doc)
            except Exception:
                pass
        elif doc is not None:
            self._page_count = len(doc)
        self.sync_file(self._current_path)

    def sync_file(self, filepath):
        self.text_editor.clear()
        self.spin_start.setMaximum(self._page_count)
        self.spin_end.setMaximum(self._page_count)
        self.spin_end.setValue(min(3, self._page_count))

    def pull_text(self):
        if not self._current_path:
            QMessageBox.warning(self, "Error", "No PDF loaded.")
            return

        start = self.spin_start.value()
        end = self.spin_end.value()
        ignore = self.chk_ignore.isChecked()

        text = extract_filtered_blocks(self._current_path, ignore, start, end)
        text = sanitize_extracted_text(text, collapse_whitespace=True)
        self.text_editor.setPlainText(text)

        self.status_lbl.setText(f"Extracted {len(text)} characters.")
        color = self.theme['success'] if self.theme else "#00cc66"
        self.status_lbl.setStyleSheet(f"color: {color}; margin-top: 5px;")

    def request_generation(self):
        """Emits an intent to the background service instead of spawning a thread."""
        text_to_read = self.text_editor.toPlainText().strip()
        text_to_read = sanitize_extracted_text(text_to_read, collapse_whitespace=True)
        if not text_to_read:
            QMessageBox.warning(self, "Error", "No text to generate audio from. Pull text first.")
            return

        self.btn_generate.setEnabled(False)

        display_voice = self.voice_combo.currentText()
        voice_file = self.voice_mapping.get(display_voice, display_voice)

        speed_str = self.speed_combo.currentText()
        speed = 1.0
        if "1.2x" in speed_str: speed = 1.2
        elif "1.5x" in speed_str: speed = 1.5

        # Fire and forget. The service handles the rest.
        self.bus.tts_action_requested.emit(
            TTSIntent.GENERATE,
            TTSPayload(text=text_to_read, voice_file=voice_file, speed=speed)
        )

    def _handle_status_update(self, event: TTSStatus, payload: TTSStatusPayload):
        """Reacts to state changes from the background service."""
        status = event
        msg = payload.get("msg", "")

        if status == TTSStatus.VOICES_LOADED:
            self.voice_combo.clear()
            self.voice_mapping = payload.get("voices", {})
            for display_name in self.voice_mapping.keys():
                self.voice_combo.addItem(display_name)
            if not self.voice_mapping:
                self.voice_combo.addItem("No models found")
            return

        self.status_lbl.setText(msg)

        if status == TTSStatus.RUNNING:
            color = self.theme['warning'] if self.theme else "#ffaa00"
            self.status_lbl.setStyleSheet(f"color: {color}; margin-top: 5px;")
        elif status == TTSStatus.COMPLETE:
            self.btn_generate.setEnabled(True)
            color = self.theme['success'] if self.theme else "#00cc66"
            self.status_lbl.setStyleSheet(f"color: {color}; margin-top: 5px;")
        elif status == TTSStatus.ERROR:
            self.btn_generate.setEnabled(True)
            color = self.theme['error'] if self.theme else "#ff4444"
            self.status_lbl.setStyleSheet(f"color: {color}; margin-top: 5px;")
