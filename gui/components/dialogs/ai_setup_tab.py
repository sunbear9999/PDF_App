"""AI Setup: what do you want to do, what does that need, and every setting behind it.

The first part (``ai_setup/goals_page.py``) is for everyone. “Full list and advanced settings”
holds every backend, model and voice and the model roles. Actions go out as
``ai_setup_action_requested``; ``ai_setup_state_changed`` and the installation queue report back.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Dict, Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from gui.base.core import FALLBACK_THEME
from gui.components.ai_setup.defaults_section import DefaultsSection
from gui.components.ai_setup.goals_page import GoalsPage
from gui.components.ai_setup.models_section import ModelsSection
from gui.components.ai_setup.optional_models_section import OptionalModelsSection
from gui.components.ai_setup.rows import _BackendCard, _CatalogModelRow, _CatalogVoiceRow
from gui.components.ai_setup.voices_section import VoicesSection
from gui.components.install_queue_panel import InstallQueuePanel
from gui.components.settings_styles import divider, section_header, theme_value as _t
from gui.theme.live_style import hold_theme, themed_style

if TYPE_CHECKING:
    from gui.app_context import AppContext


class AISetupSettingsTab(ModelsSection, VoicesSection, OptionalModelsSection, DefaultsSection, QWidget):
    """The AI Setup page of Settings; its parts share the state set up here."""

    def __init__(self, app_context: "AppContext", theme: dict, parent=None):
        super().__init__(parent)
        self._ctx = app_context
        self._bus = app_context.bus
        self._theme = {**FALLBACK_THEME, **theme}
        hold_theme(self, "_theme")

        self._backend_cards: Dict[str, _BackendCard] = {}
        self._catalog_rows: Dict[str, Dict[str, _CatalogModelRow]] = {}
        self._voice_catalog_rows: Dict[str, _CatalogVoiceRow] = {}
        self._active_backend_id: str = ""

        self._role_combos: Dict[str, QComboBox] = {}
        self._role_download_buttons: Dict[str, QPushButton] = {}
        self._role_help_labels: Dict[str, QLabel] = {}
        self._role_downloads_by_model: Dict[str, set[str]] = {}
        self._processing_mode_combo: Optional[QComboBox] = None
        self._background_level_combo: Optional[QComboBox] = None
        self._auto_transcribe_combo: Optional[QComboBox] = None
        self._intelligence_checks: Dict[str, QCheckBox] = {}
        self._dep_rows: Dict[str, Dict[str, object]] = {}

        self._build_ui()
        self._connect_signals()

        QTimer.singleShot(0, self, self._refresh_all)

    def _build_ui(self) -> None:
        t = self._theme

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        themed_style(scroll, lambda t: (
            f"QScrollArea {{ background: {_t(t, 'bg_main')}; border: none; }}"
            f"QScrollArea > QWidget > QWidget {{ background: {_t(t, 'bg_main')}; }}"
            f"QScrollBar:vertical {{ background: {_t(t, 'bg_panel')}; width: 8px; border: none; }}"
            f"QScrollBar::handle:vertical {{ background: {_t(t, 'border')}; border-radius: 4px; min-height: 20px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"), t)
        installs = getattr(self._ctx, "install_manager", None)
        if installs is not None:            # above the scrolling part, so Cancel is always in view
            self._queue_panel = InstallQueuePanel(installs, self)
            root.addWidget(self._queue_panel)
        root.addWidget(scroll)

        self._scroll = scroll
        content = QWidget()
        themed_style(content, lambda t: f"background: {_t(t, 'bg_main')};", t)
        scroll.setWidget(content)
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 16, 20, 24)
        lay.setSpacing(16)
        lay.addWidget(self._build_global_toggle(t))
        lay.addWidget(self._make_divider(t))
        self._goals = None
        if getattr(self._ctx, "capability_service", None) is not None:
            self._goals = GoalsPage(self._ctx, t, content)
            lay.addWidget(self._goals)
            lay.addWidget(self._make_divider(t))
        lay.addWidget(self._build_advanced(t))
        lay.addStretch()

    def _build_advanced(self, t: dict) -> QWidget:
        """Everything else, closed at first: most people never need it."""
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        self._advanced_toggle = QToolButton()
        self._advanced_toggle.setText("Full list and advanced settings")
        self._advanced_toggle.setCheckable(True)
        self._advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        themed_style(self._advanced_toggle, lambda t: (
            f"QToolButton {{ color: {_t(t, 'text_main')}; background: transparent; border: none; "
            "font-size: 14px; font-weight: 700; padding: 4px 2px; }"), t)
        lay.addWidget(self._advanced_toggle)
        self._advanced = QWidget(box)
        inner = QVBoxLayout(self._advanced)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(16)
        self._advanced.setVisible(self._goals is None)
        self._advanced_toggle.setVisible(self._goals is not None)
        self._advanced_toggle.toggled.connect(self._show_advanced)
        inner.addWidget(self._build_hardware_section(t))
        inner.addWidget(self._make_divider(t))
        self._backends_section = self._build_backends_section(t)
        inner.addWidget(self._backends_section)
        inner.addWidget(self._make_divider(t))
        self._models_section = self._build_models_section(t)
        inner.addWidget(self._models_section)
        inner.addWidget(self._make_divider(t))
        self._voices_section = self._build_tts_section(t)
        inner.addWidget(self._voices_section)
        inner.addWidget(self._make_divider(t))
        try:
            inner.addWidget(self._build_pipeline_models_section(t))
            inner.addWidget(self._make_divider(t))
        except Exception as exc:  # never let this optional section break Settings
            print(f"[AISetup] optional models section failed: {exc}")
        inner.addWidget(self._build_defaults_section(t))
        lay.addWidget(self._advanced)
        return box

    def _show_advanced(self, on: bool) -> None:
        self._advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self._advanced.setVisible(on)

    # ------------------------------------------------------------- pointing at one item

    def focus_item(self, target: str) -> None:
        """Bring ``target`` into view: “backend:ollama”, “dependency:gliner_multi”, “ai_toggle”, …"""
        widget = self._ai_toggle_btn if target == "ai_toggle" else None
        if widget is None and self._goals is not None and self._goals.show_item(target):
            widget = self._goals.shown_card
        if widget is None:
            self._advanced_toggle.setChecked(True)
            widget = self._advanced_widget(target)
        QTimer.singleShot(0, widget, lambda w=widget: self._bring_into_view(w))    # after the layout has settled

    def _advanced_widget(self, target: str) -> QWidget:
        kind, _, ident = target.partition(":")
        if kind == "dependency" and ident in self._dep_rows:
            return self._dep_rows[ident]["status"].parentWidget()
        return {"backend": self._backends_section, "voice": self._voices_section,
                "program": self._voices_section}.get(kind, self._models_section)

    def _bring_into_view(self, widget: QWidget) -> None:
        """Its top near the top: a card can be taller than the visible part."""
        self._scroll.widget().layout().activate()
        top = widget.mapTo(self._scroll.widget(), widget.rect().topLeft()).y()
        self._scroll.verticalScrollBar().setValue(max(0, top - 40))
        widget.setFocus()

    def _make_divider(self, t: dict) -> QFrame:
        return divider(t)

    def _make_section_hdr(self, text: str, t: dict) -> QLabel:
        return section_header(text, t)

    def _build_global_toggle(self, t: dict) -> QWidget:

        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        lbl = QLabel("AI Features")
        themed_style(lbl, lambda t: f"color: {_t(t, 'text_main')}; font-size: 14px; font-weight: 700; background: transparent;", t)

        desc = QLabel("Enable or disable all AI features app-wide")
        themed_style(desc, lambda t: f"color: {_t(t, 'text_muted')}; font-size: 12px; background: transparent;", t)

        self._ai_toggle_btn = QPushButton("Enabled")
        self._ai_toggle_btn.setCheckable(True)
        self._ai_toggle_btn.setChecked(True)
        self._ai_toggle_btn.setFixedHeight(32)
        self._ai_toggle_btn.setFixedWidth(100)
        themed_style(self._ai_toggle_btn, lambda t: (
            f"QPushButton {{ background: {_t(t, 'accent')}; color: #fff; border: none; "
            f"border-radius: 5px; font-weight: 700; font-size: 12px; }}"
            f"QPushButton:!checked {{ background: {_t(t,'bg_panel','#333')}; "
            f"color: {_t(t, 'warning', '#ffaa00')}; border: 1px solid {_t(t, 'warning', '#ffaa00')}88; }}"), t)
        self._ai_toggle_btn.toggled.connect(self._on_ai_toggle_clicked)

        lay.addWidget(lbl)
        lay.addWidget(desc)
        lay.addStretch()
        lay.addWidget(self._ai_toggle_btn)
        return w

    def _connect_signals(self) -> None:
        self._bus.ai_setup_state_changed.connect(self._on_state_changed)
        if getattr(self._ctx, "install_manager", None) is not None:
            self._ctx.install_manager.changed.connect(self._on_install_changed)

    def _on_state_changed(self, event, payload) -> None:
        from core.events.domains.ai_setup_events import AISetupEvent

        if event == AISetupEvent.BACKEND_STATUS_CHANGED:
            self._refresh_backend_cards()
            if payload.message in ("installed", "uninstalled", "active", "startup_check_complete"):
                self._refresh_models_section()
        elif event == AISetupEvent.MODEL_LIST_CHANGED:
            self._refresh_models_section()
        elif event in (AISetupEvent.MODEL_ROLES_CHANGED, AISetupEvent.INTELLIGENCE_SETTINGS_CHANGED):
            self._refresh_models_section()
        elif event == AISetupEvent.TTS_VOICE_LIST_CHANGED:
            self._refresh_tts_section()
        elif event == AISetupEvent.PROGRESS:
            self._handle_progress(payload)
        elif event in (AISetupEvent.OPERATION_COMPLETE, AISetupEvent.OPERATION_FAILED):
            self._handle_op_result(event, payload)
        elif event == AISetupEvent.AI_TOGGLE_CHANGED:
            enabled = bool((payload.data or {}).get("enabled", True))
            self._ai_toggle_btn.blockSignals(True)
            self._ai_toggle_btn.setChecked(enabled)
            self._ai_toggle_btn.setText("Enabled" if enabled else "Disabled")
            self._ai_toggle_btn.blockSignals(False)

    def _handle_progress(self, payload) -> None:
        bid, mid, vid = payload.backend_id, payload.model_id, payload.voice_id
        msg, pct = payload.message, payload.pct

        if bid and not mid and not vid:
            card = self._backend_cards.get(bid)
            if card:
                card.show_progress(msg, pct)
        elif bid and mid:
            row = self._catalog_rows.get(bid, {}).get(mid)
            if row:
                row.show_progress(msg, pct)
            for role in self._role_downloads_by_model.get(mid, set()):
                btn = self._role_download_buttons.get(role)
                if btn:
                    btn.setVisible(True)
                    btn.setEnabled(False)
                    label = f"{max(0, min(100, int(pct or 0)))}%" if pct is not None else "Downloading"
                    btn.setText(label)
        elif vid:
            row = self._voice_catalog_rows.get(vid)
            if row:
                row.show_progress(msg, pct)
            else:
                self._piper_progress.show_progress(msg, pct)

    def _handle_op_result(self, event, payload) -> None:
        from core.events.domains.ai_setup_events import AISetupEvent

        success = (event == AISetupEvent.OPERATION_COMPLETE)
        bid, mid, vid = payload.backend_id, payload.model_id, payload.voice_id

        if bid and not mid:
            card = self._backend_cards.get(bid)
            if card:
                card.hide_progress()
                if success:
                    card.clear_error()
                    card.refresh(self._active_backend_id, getattr(self, "_setup_snapshot", {}).get("backends", {}).get(card._spec.id))
                else:
                    card.show_error(payload.message)
                    card.refresh(self._active_backend_id, getattr(self, "_setup_snapshot", {}).get("backends", {}).get(card._spec.id))
        elif bid and mid:
            row = self._catalog_rows.get(bid, {}).get(mid)
            if row:
                row.mark_installed() if success else row.reset_button()
            for role in list(self._role_downloads_by_model.get(mid, set())):
                btn = self._role_download_buttons.get(role)
                if btn:
                    if success:
                        btn.setText("Installed")
                        btn.setEnabled(False)
                        btn.setVisible(False)
                    else:
                        btn.setText("Download")
                        btn.setEnabled(True)
                        btn.setVisible(True)
            self._role_downloads_by_model.pop(mid, None)
            if success:
                self._refresh_models_section()
        elif vid:
            row = self._voice_catalog_rows.get(vid)
            if row:
                row.mark_installed() if success else row.reset_button()
            self._piper_progress.hide_progress()
            if success:
                self._refresh_tts_section()

    def _refresh_all(self) -> None:
        self._refresh_hardware()
        self._sync_ai_toggle()
        self._populate_backend_cards()
        self._refresh_backend_cards()
        self._refresh_models_section()
        self._refresh_tts_section()

    def _sync_ai_toggle(self) -> None:
        svc = getattr(self._ctx, "ai_setup_service", None)
        if not svc:
            return
        try:
            enabled = not svc.is_ai_disabled_by_user()
            self._ai_toggle_btn.blockSignals(True)
            self._ai_toggle_btn.setChecked(enabled)
            self._ai_toggle_btn.setText("Enabled" if enabled else "Disabled")
            self._ai_toggle_btn.blockSignals(False)
        except Exception:
            pass

    def _on_ai_toggle_clicked(self, checked: bool) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._ai_toggle_btn.setText("Enabled" if checked else "Disabled")
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.TOGGLE_AI, AISetupPayload(data={"enabled": checked}),
        )

    def apply_changes(self) -> None:
        self._on_save_defaults()

    def apply_theme(self, theme: dict) -> None:
        self._theme = {**FALLBACK_THEME, **theme}
        # Rebuild the entire UI with the new theme
        # (simpler than re-styling every individual widget)
        old_lay = self.layout()
        while old_lay.count():
            item = old_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._backend_cards.clear()
        self._catalog_rows.clear()
        self._voice_catalog_rows.clear()
        self._build_ui()
        QTimer.singleShot(0, self, self._refresh_all)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
