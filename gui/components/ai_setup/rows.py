"""One row or card per backend, model and voice, for the full list in AI Setup."""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from gui.components.settings_styles import (
    theme_value as _t, label_style as _label_style, card_style as _card_style, btn_primary as _btn_primary,
    btn_danger as _btn_danger, btn_default as _btn_default, btn_small_remove as _btn_small_remove,
    progress_bar_style as _progress_bar_style,
)
from gui.icons import with_icon
from gui.theme.live_style import hold_theme, themed_style, themed_text


class _TagBadge(QLabel):
    _TAG_COLORS = {
        "chat":      ("#1a1a4a", "#8888ff"),
        "embedding": ("#0a2a1a", "#44cc88"),
        "vision":    ("#2a1a0a", "#cc8844"),
        "tts":       ("#2a0a3a", "#aa66cc"),
    }

    def __init__(self, tag: str, parent=None):
        super().__init__(tag, parent)
        bg, fg = self._TAG_COLORS.get(tag, ("#222", "#888"))
        self.setStyleSheet(
            f"background: {bg}; color: {fg}; border-radius: 4px; "
            f"padding: 1px 6px; font-size: 11px; font-weight: 600;"
        )


class _ProgressRow(QWidget):
    def __init__(self, t: dict, parent=None):
        super().__init__(parent)
        self._t = t
        hold_theme(self, "_t")
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(8)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setFixedHeight(10)
        self._bar.setTextVisible(False)
        themed_style(self._bar, _progress_bar_style, t)
        self._lbl = QLabel()
        themed_style(self._lbl, lambda t: _label_style(t, muted=True, size=11), t)
        self._lbl.setFixedWidth(180)
        lay.addWidget(self._bar, 1)
        lay.addWidget(self._lbl)

    def show_progress(self, msg: str, pct: int) -> None:
        self._bar.setValue(pct)
        self._lbl.setText(msg)
        self.setVisible(True)

    def hide_progress(self) -> None:
        self.setVisible(False)
        self._bar.setValue(0)
        self._lbl.setText("")


class _BackendCard(QFrame):
    def __init__(self, spec, t: dict, bus, parent=None):
        super().__init__(parent)
        self._spec = spec
        self._t = t
        hold_theme(self, "_t")
        self._bus = bus
        self.setFrameShape(QFrame.Shape.StyledPanel)
        themed_style(self, lambda t: f"QFrame {{ {_card_style(t)} }}", t)
        self._build_ui(t)

    def _build_ui(self, t: dict) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        # Header row
        h = QHBoxLayout()
        name = QLabel(self._spec.name)
        themed_style(name, lambda t: (
            f"color: {_t(t,'text_main','#fff')}; background: transparent; "
            f"font-size: 14px; font-weight: 700; border: none;"), t)
        self._status_lbl = QLabel()
        self._status_lbl.setStyleSheet("background: transparent; border: none;")
        h.addWidget(name)
        h.addStretch()
        h.addWidget(self._status_lbl)
        lay.addLayout(h)

        desc = QLabel(self._spec.description)
        desc.setWordWrap(True)
        themed_style(desc, lambda t: _label_style(t, muted=True, size=12) + " border: none;", t)
        lay.addWidget(desc)

        self._progress = _ProgressRow(t)
        lay.addWidget(self._progress)

        # Error label (shown when an install/uninstall fails)
        self._error_lbl = QLabel()
        self._error_lbl.setWordWrap(True)
        self._error_lbl.setVisible(False)
        themed_style(self._error_lbl, lambda t: (
            f"color: {_t(t,'error','#ff6666')}; background: {_t(t,'error','#cc3333')}22; "
            f"border: 1px solid {_t(t,'error','#cc3333')}66; border-radius: 4px; "
            f"padding: 6px 10px; font-size: 12px;"), t)
        lay.addWidget(self._error_lbl)

        # Post-install notes (shown only after successful install)
        self._notes_lbl = QLabel()
        self._notes_lbl.setWordWrap(True)
        self._notes_lbl.setVisible(False)
        themed_style(self._notes_lbl, lambda t: (
            f"color: {_t(t,'text_main','#ddd')}; background: {_t(t,'accent','#0078D7')}18; "
            f"border: 1px solid {_t(t,'accent','#0078D7')}44; border-radius: 4px; "
            f"padding: 6px 10px; font-size: 12px; border: none;"), t)
        lay.addWidget(self._notes_lbl)

        btn_row = QHBoxLayout()
        self._install_btn = QPushButton("Install")
        self._install_btn.setFixedHeight(30)
        themed_style(self._install_btn, _btn_primary, t)
        self._uninstall_btn = QPushButton("Uninstall")
        self._uninstall_btn.setFixedHeight(30)
        themed_style(self._uninstall_btn, _btn_danger, t)
        self._activate_btn = QPushButton("Set Active")
        self._activate_btn.setFixedHeight(30)
        themed_style(self._activate_btn, _btn_default, t)
        btn_row.addWidget(self._install_btn)
        btn_row.addWidget(self._activate_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._uninstall_btn)
        lay.addLayout(btn_row)

        self._install_btn.clicked.connect(self._on_install)
        self._uninstall_btn.clicked.connect(self._on_uninstall)
        self._activate_btn.clicked.connect(self._on_activate)

    def refresh(self, active_backend_id: str = "", state=None) -> None:
        if state is None:
            self._status_lbl.setText('Checking readiness…')
            for button in (self._install_btn, self._uninstall_btn, self._activate_btn):
                button.setEnabled(False)
            return
        installed = bool((state or {}).get('installed'))
        version = (state or {}).get('version')
        is_active = self._spec.id == active_backend_id
        if installed:
            ver_str = f"  v{version}" if version else ""
            label = f"Active{ver_str}" if is_active else f"Installed{ver_str}"
            role = "success"
        else:
            label, role = "Not installed", "text_muted"

        with_icon(self._status_lbl, "success" if installed else "unset", color=role)
        themed_text(self._status_lbl, lambda t: f"<span style='color:{_t(t, role)}; font-weight:600;'>{label}</span>", self._t)
        self._status_lbl.setToolTip(str(state.get('error') or ''))
        self._install_btn.setVisible(not installed)
        self._install_btn.setEnabled(True)
        self._install_btn.setText("Install")
        self._uninstall_btn.setVisible(installed)
        self._uninstall_btn.setEnabled(True)
        self._activate_btn.setVisible(installed and not is_active)
        self._activate_btn.setEnabled(installed and not is_active)

        # Show setup notes when installed
        notes = getattr(self._spec, "install_notes", "")
        if installed and notes:
            self._notes_lbl.setText(notes.replace("\n", "<br>"))
            self._notes_lbl.setVisible(True)
        else:
            self._notes_lbl.setVisible(False)

    def show_error(self, msg: str) -> None:
        self._error_lbl.setText(msg.strip())
        self._error_lbl.setVisible(True)
        self._install_btn.setEnabled(True)
        self._install_btn.setText("Retry")

    def clear_error(self) -> None:
        self._error_lbl.setVisible(False)
        self._error_lbl.setText("")

    def show_progress(self, msg: str, pct: int) -> None:
        self.clear_error()
        self._progress.show_progress(msg, pct)

    def hide_progress(self) -> None:
        self._progress.hide_progress()

    def _on_install(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._install_btn.setEnabled(False)
        self._install_btn.setText("Installing…")
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.INSTALL_BACKEND, AISetupPayload(backend_id=self._spec.id),
        )

    def _on_uninstall(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._uninstall_btn.setEnabled(False)
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.UNINSTALL_BACKEND, AISetupPayload(backend_id=self._spec.id),
        )

    def _on_activate(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.SET_ACTIVE_BACKEND, AISetupPayload(backend_id=self._spec.id),
        )


class _InstalledModelRow(QWidget):
    def __init__(self, model_info, backend_id: str, t: dict, bus, parent=None):
        super().__init__(parent)
        self._model = model_info
        self._backend_id = backend_id
        self._bus = bus
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(8)

        name = QLabel(model_info.name or model_info.id)
        themed_style(name, lambda t: f"color: {_t(t,'text_main','#fff')}; font-weight: 600; background: transparent;", t)

        size_lbl = QLabel(f"{model_info.size_gb:.1f} GB")
        themed_style(size_lbl, lambda t: _label_style(t, muted=True, size=11) + " background: transparent;", t)
        size_lbl.setFixedWidth(52)

        tags_w = QWidget()
        tags_w.setStyleSheet("background: transparent;")
        tags_lay = QHBoxLayout(tags_w)
        tags_lay.setContentsMargins(0, 0, 0, 0)
        tags_lay.setSpacing(4)
        for tag in (model_info.tags or []):
            tags_lay.addWidget(_TagBadge(tag))
        tags_lay.addStretch()

        rm_btn = QPushButton("Remove")
        rm_btn.setFixedHeight(24)
        rm_btn.setFixedWidth(68)
        themed_style(rm_btn, _btn_small_remove, t)
        rm_btn.clicked.connect(self._on_remove)

        lay.addWidget(name)
        lay.addWidget(size_lbl)
        lay.addWidget(tags_w, 1)
        lay.addWidget(rm_btn)

    def _on_remove(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.REMOVE_MODEL,
            AISetupPayload(backend_id=self._backend_id, model_id=self._model.id),
        )


class _CatalogModelRow(QFrame):
    def __init__(self, model_info, backend_id: str, t: dict, bus, parent=None):
        super().__init__(parent)
        self._model = model_info
        self._backend_id = backend_id
        self._t = t
        hold_theme(self, "_t")
        self._bus = bus
        self.setFrameShape(QFrame.Shape.NoFrame)
        themed_style(self, lambda t: (
            f"QFrame {{ background: {_t(t,'bg_input','#2a2a2a')}; "
            f"border: 1px solid {_t(t,'border','#444')}; border-radius: 6px; }}"), t)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)

        top = QHBoxLayout()

        # Name + recommended badge
        name_col = QVBoxLayout()
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name_lbl = QLabel(model_info.name)
        themed_style(name_lbl, lambda t: (
            f"color: {_t(t,'text_main','#fff')}; font-weight: 600; font-size: 13px; "
            f"background: transparent; border: none;"), t)
        name_row.addWidget(name_lbl)
        if model_info.recommended:
            star = with_icon(QLabel("Recommended"), "focus")
            themed_style(star, lambda t: (
                f"color: {_t(t,'warning','#ffaa00')}; font-size: 11px; "
                f"font-weight: 600; background: transparent; border: none;"), t)
            name_row.addWidget(star)
        name_row.addStretch()
        name_col.addLayout(name_row)

        if model_info.description:
            desc = QLabel(model_info.description)
            themed_style(desc, lambda t: _label_style(t, muted=True, size=11) + " border: none;", t)
            desc.setWordWrap(True)
            name_col.addWidget(desc)

        size_lbl = QLabel(f"{model_info.size_gb:.1f} GB")
        themed_style(size_lbl, lambda t: _label_style(t, muted=True, size=11) + " border: none;", t)
        size_lbl.setFixedWidth(52)

        tags_w = QWidget()
        tags_w.setStyleSheet("background: transparent;")
        tags_lay = QHBoxLayout(tags_w)
        tags_lay.setContentsMargins(0, 0, 0, 0)
        tags_lay.setSpacing(4)
        for tag in (model_info.tags or []):
            tags_lay.addWidget(_TagBadge(tag))

        self._dl_btn = QPushButton("Download")
        self._dl_btn.setFixedHeight(28)
        self._dl_btn.setFixedWidth(86)
        themed_style(self._dl_btn, _btn_primary, t)
        self._dl_btn.clicked.connect(self._on_download)

        top.addLayout(name_col, 1)
        top.addWidget(size_lbl)
        top.addWidget(tags_w)
        top.addWidget(self._dl_btn)
        lay.addLayout(top)

        self._progress = _ProgressRow(t)
        lay.addWidget(self._progress)

    def mark_installed(self) -> None:
        self._dl_btn.setText("Installed")
        self._dl_btn.setEnabled(False)
        themed_style(self._dl_btn, lambda t: (
            f"background: {_t(t,'success','#00aa55')}33; "
            f"color: {_t(t,'success','#00cc66')}; "
            f"border: 1px solid {_t(t,'success','#00aa55')}; "
            f"border-radius: 4px; padding: 1px 10px; font-size: 12px;"), self._t)

    def show_progress(self, msg: str, pct: int) -> None:
        self._dl_btn.setEnabled(False)
        self._progress.show_progress(msg, pct)

    def reset_button(self) -> None:
        self._dl_btn.setEnabled(True)
        self._dl_btn.setText("Download")
        themed_style(self._dl_btn, _btn_primary, self._t)
        self._progress.hide_progress()

    def _on_download(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._dl_btn.setEnabled(False)
        self._dl_btn.setText("Queued…")
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.PULL_MODEL,
            AISetupPayload(backend_id=self._backend_id, model_id=self._model.id),
        )


class _InstalledVoiceRow(QWidget):
    def __init__(self, voice_info, t: dict, bus, parent=None):
        super().__init__(parent)
        self._voice = voice_info
        self._bus = bus
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(8)

        if voice_info.recommended:
            star = with_icon(QLabel(""), "focus")
            themed_style(star, lambda t: f"color: {_t(t,'warning','#ffaa00')}; background: transparent;", t)
            lay.addWidget(star)

        name = QLabel(voice_info.name or voice_info.id)
        themed_style(name, lambda t: f"color: {_t(t,'text_main','#fff')}; font-weight: 600; background: transparent;", t)
        size_lbl = QLabel(f"{voice_info.size_mb:.0f} MB")
        themed_style(size_lbl, lambda t: _label_style(t, muted=True, size=11) + " background: transparent;", t)
        size_lbl.setFixedWidth(52)
        lang_lbl = QLabel(voice_info.language)
        themed_style(lang_lbl, lambda t: _label_style(t, muted=True, size=11) + " background: transparent;", t)

        rm_btn = QPushButton("Remove")
        rm_btn.setFixedHeight(24)
        rm_btn.setFixedWidth(68)
        themed_style(rm_btn, _btn_small_remove, t)
        rm_btn.clicked.connect(self._on_remove)

        lay.addWidget(name)
        lay.addWidget(size_lbl)
        lay.addWidget(lang_lbl)
        lay.addStretch()
        lay.addWidget(rm_btn)

    def _on_remove(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.REMOVE_TTS_VOICE, AISetupPayload(voice_id=self._voice.id),
        )


class _CatalogVoiceRow(QFrame):
    def __init__(self, voice_info, t: dict, bus, parent=None):
        super().__init__(parent)
        self._voice = voice_info
        self._t = t
        hold_theme(self, "_t")
        self._bus = bus
        self.setFrameShape(QFrame.Shape.NoFrame)
        themed_style(self, lambda t: (
            f"QFrame {{ background: {_t(t,'bg_input','#2a2a2a')}; "
            f"border: 1px solid {_t(t,'border','#444')}; border-radius: 6px; }}"), t)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)

        top = QHBoxLayout()
        name = QLabel(voice_info.name or voice_info.id)
        themed_style(name, lambda t: (
            f"color: {_t(t,'text_main','#fff')}; font-weight: 600; font-size: 13px; "
            f"background: transparent; border: none;"), t)
        size_lbl = QLabel(f"{voice_info.size_mb:.0f} MB")
        themed_style(size_lbl, lambda t: _label_style(t, muted=True, size=11) + " border: none;", t)
        size_lbl.setFixedWidth(52)
        lang_lbl = QLabel(voice_info.language)
        themed_style(lang_lbl, lambda t: _label_style(t, muted=True, size=11) + " border: none;", t)
        lang_lbl.setFixedWidth(52)

        self._dl_btn = QPushButton("Download")
        self._dl_btn.setFixedHeight(28)
        self._dl_btn.setFixedWidth(86)
        themed_style(self._dl_btn, _btn_primary, t)
        self._dl_btn.clicked.connect(self._on_download)

        top.addWidget(name, 1)
        top.addWidget(size_lbl)
        top.addWidget(lang_lbl)
        top.addWidget(self._dl_btn)
        lay.addLayout(top)

        if voice_info.description:
            desc = QLabel(voice_info.description)
            themed_style(desc, lambda t: _label_style(t, muted=True, size=11) + " border: none;", t)
            lay.addWidget(desc)

        self._progress = _ProgressRow(t)
        lay.addWidget(self._progress)

    def mark_installed(self) -> None:
        self._dl_btn.setText("Installed")
        self._dl_btn.setEnabled(False)
        themed_style(self._dl_btn, lambda t: (
            f"background: {_t(t,'success','#00aa55')}33; "
            f"color: {_t(t,'success','#00cc66')}; "
            f"border: 1px solid {_t(t,'success','#00aa55')}; "
            f"border-radius: 4px; padding: 1px 10px; font-size: 12px;"), self._t)

    def show_progress(self, msg: str, pct: int) -> None:
        self._dl_btn.setEnabled(False)
        self._progress.show_progress(msg, pct)

    def reset_button(self) -> None:
        self._dl_btn.setEnabled(True)
        self._dl_btn.setText("Download")
        themed_style(self._dl_btn, _btn_primary, self._t)
        self._progress.hide_progress()

    def _on_download(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._dl_btn.setEnabled(False)
        self._dl_btn.setText("Queued…")
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.PULL_TTS_VOICE, AISetupPayload(voice_id=self._voice.id),
        )
