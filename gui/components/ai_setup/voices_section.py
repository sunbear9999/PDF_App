"""AI Setup, full list: Piper and its voices.

A part of ``AISetupSettingsTab``, which holds the shared state (``_ctx``, ``_bus``, ``_theme``,
``_setup_snapshot``).
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.events.domains.ai_setup_events import PIPER_PROGRAM
from gui.components.ai_setup.rows import _InstalledVoiceRow, _CatalogVoiceRow, _ProgressRow
from gui.components.settings_styles import theme_value as _t, label_style as _label_style, btn_primary as _btn_primary
from gui.icons import with_icon
from gui.theme.live_style import themed_style, themed_text


class VoicesSection:
    def _build_tts_section(self, t: dict) -> QWidget:

        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        hdr_row = QHBoxLayout()
        hdr_row.addWidget(self._make_section_hdr("Text-to-Speech Voices", t))
        hdr_row.addStretch()
        self._piper_status_lbl = QLabel("Checking…")
        themed_style(self._piper_status_lbl, lambda t: _label_style(t, muted=True, size=12), t)
        self._piper_install_btn = QPushButton("Install Piper")
        self._piper_install_btn.setFixedHeight(28)
        themed_style(self._piper_install_btn, _btn_primary, t)
        self._piper_install_btn.setVisible(False)
        self._piper_install_btn.clicked.connect(self._on_install_piper)
        hdr_row.addWidget(self._piper_status_lbl)
        hdr_row.addWidget(self._piper_install_btn)
        lay.addLayout(hdr_row)

        self._piper_progress = _ProgressRow(t)
        lay.addWidget(self._piper_progress)

        inst_hdr = QLabel("Installed Voices")
        themed_style(inst_hdr, lambda t: f"color: {_t(t, 'text_muted')}; font-size: 12px; font-weight: 600; background: transparent;", t)
        lay.addWidget(inst_hdr)

        self._installed_voices_container = QWidget()
        themed_style(self._installed_voices_container, lambda t: f"background: {_t(t, 'bg_main')};", t)
        self._installed_voices_lay = QVBoxLayout(self._installed_voices_container)
        self._installed_voices_lay.setContentsMargins(0, 0, 0, 0)
        self._installed_voices_lay.setSpacing(2)
        lay.addWidget(self._installed_voices_container)

        self._no_voices_lbl = QLabel("No voices installed. Download one below.")
        themed_style(self._no_voices_lbl, lambda t: _label_style(t, muted=True, size=12), t)
        lay.addWidget(self._no_voices_lbl)

        avail_hdr = QLabel("Available Voices")
        themed_style(avail_hdr, lambda t: f"color: {_t(t, 'text_muted')}; font-size: 12px; font-weight: 600; background: transparent;", t)
        lay.addWidget(avail_hdr)

        self._voice_catalog_container = QWidget()
        themed_style(self._voice_catalog_container, lambda t: f"background: {_t(t, 'bg_main')};", t)
        self._voice_catalog_lay = QVBoxLayout(self._voice_catalog_container)
        self._voice_catalog_lay.setContentsMargins(0, 0, 0, 0)
        self._voice_catalog_lay.setSpacing(4)
        lay.addWidget(self._voice_catalog_container)
        return w

    def _refresh_tts_section(self) -> None:
        self._request_setup_snapshot()

    def _apply_tts_section(self):
        from core.backends.tts_backend import VOICE_CATALOG
        t = self._theme

        piper_ok = bool(getattr(self, '_setup_snapshot', {}).get('piper_installed'))
        role, weight, text = (("success", 600, "Piper installed") if piper_ok
                              else ("text_muted", 400, "Piper not installed"))
        with_icon(self._piper_status_lbl, "success" if piper_ok else "unset", color=role)
        themed_text(self._piper_status_lbl,
                    lambda t: f"<span style='color:{_t(t, role)}; font-weight:{weight};'>{text}</span>", t)
        self._piper_install_btn.setVisible(not piper_ok)

        self._clear_layout(self._installed_voices_lay)
        installed = getattr(self, '_setup_snapshot', {}).get('voices') or []
        self._no_voices_lbl.setVisible(len(installed) == 0)
        for v in installed:
            self._installed_voices_lay.addWidget(_InstalledVoiceRow(v, t, self._bus))

        installed_ids = {v.id for v in installed}
        self._clear_layout(self._voice_catalog_lay)
        self._voice_catalog_rows.clear()
        for v in VOICE_CATALOG:
            row = _CatalogVoiceRow(v, t, self._bus)
            if v.id in installed_ids:
                row.mark_installed()
            self._voice_catalog_lay.addWidget(row)
            self._voice_catalog_rows[v.id] = row

    def _on_install_piper(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._piper_install_btn.setEnabled(False)
        self._piper_install_btn.setText("Installing…")
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.PULL_TTS_VOICE, AISetupPayload(voice_id=PIPER_PROGRAM),
        )
