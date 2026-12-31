"""AI Setup, full list: Which model does what, and what runs in the background.

A part of ``AISetupSettingsTab``, which holds the shared state (``_ctx``, ``_bus``, ``_theme``,
``_setup_snapshot``).
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from gui.components.settings_styles import theme_value as _t, label_style as _label_style, btn_primary as _btn_primary, btn_default as _btn_default, input_style as _input_style
from gui.theme.live_style import themed_style


class DefaultsSection:
    def _build_defaults_section(self, t: dict) -> QWidget:

        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(self._make_section_hdr("Defaults", t))

        def _lbl(text):
            l = QLabel(text)
            themed_style(l, lambda t: f"color: {_t(t, 'text_main')}; background: transparent;", t)
            return l

        role_hdr = QLabel("Model roles")
        themed_style(role_hdr, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-weight: 700;", t)
        lay.addWidget(role_hdr)

        role_grid = QGridLayout()
        role_grid.setSpacing(8)
        role_grid.setColumnStretch(1, 1)
        self._role_combos.clear()
        self._role_download_buttons.clear()
        self._role_help_labels.clear()
        role_rows = [
            ("main_answer_model", "Main answer model:"),
            ("fast_worker_model", "Fast worker model:"),
            ("embedding_model", "Embedding model:"),
            ("reranker_model", "Reranker model:"),
            ("vision_model", "Vision model:"),
            ("transcription_model", "Transcription model:"),
            ("extraction_repair_model", "Extraction repair model:"),
        ]
        for row, (role, label) in enumerate(role_rows):
            combo = QComboBox()
            themed_style(combo, _input_style, t)
            combo.currentIndexChanged.connect(lambda _idx=0, r=role: self._update_role_download_button(r))
            download_btn = QPushButton("Download")
            download_btn.setFixedWidth(92)
            themed_style(download_btn, _btn_primary, t)
            download_btn.clicked.connect(lambda _checked=False, r=role: self._on_download_role_model(r))
            reset_btn = QPushButton("Reset")
            reset_btn.setFixedWidth(70)
            themed_style(reset_btn, _btn_default, t)
            reset_btn.clicked.connect(lambda _checked=False, r=role: self._on_reset_model_role(r))
            help_lbl = QLabel()
            help_lbl.setWordWrap(True)
            themed_style(help_lbl, lambda t: _label_style(t, muted=True, size=11), t)
            role_grid.addWidget(_lbl(label), row, 0)
            role_grid.addWidget(combo, row, 1)
            role_grid.addWidget(download_btn, row, 2)
            role_grid.addWidget(reset_btn, row, 3)
            role_grid.addWidget(help_lbl, row + len(role_rows), 1, 1, 3)
            self._role_combos[role] = combo
            self._role_download_buttons[role] = download_btn
            self._role_help_labels[role] = help_lbl
        lay.addLayout(role_grid)

        intel_hdr = QLabel("Background intelligence")
        themed_style(intel_hdr, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-weight: 700;", t)
        lay.addWidget(intel_hdr)

        intel_grid = QGridLayout()
        intel_grid.setSpacing(8)
        intel_grid.setColumnStretch(1, 1)
        self._processing_mode_combo = QComboBox()
        themed_style(self._processing_mode_combo, _input_style, t)
        for label, value in [
            ("Minimal", "minimal"), ("Balanced", "balanced"),
            ("Deep", "deep"), ("Manual", "manual"),
        ]:
            self._processing_mode_combo.addItem(label, value)
        self._background_level_combo = QComboBox()
        themed_style(self._background_level_combo, _input_style, t)
        for label, value in [
            ("Off", "off"), ("Low", "low"), ("Normal", "normal"), ("Aggressive", "aggressive"),
        ]:
            self._background_level_combo.addItem(label, value)
        self._auto_transcribe_combo = QComboBox()
        themed_style(self._auto_transcribe_combo, _input_style, t)
        for label, value in [("Never", "never"), ("Ask", "ask"), ("Always", "always")]:
            self._auto_transcribe_combo.addItem(label, value)
        intel_grid.addWidget(_lbl("Default processing mode:"), 0, 0)
        intel_grid.addWidget(self._processing_mode_combo, 0, 1)
        intel_grid.addWidget(_lbl("Background level:"), 1, 0)
        intel_grid.addWidget(self._background_level_combo, 1, 1)
        intel_grid.addWidget(_lbl("Auto-transcribe audio/video:"), 2, 0)
        intel_grid.addWidget(self._auto_transcribe_combo, 2, 1)
        lay.addLayout(intel_grid)

        stored_hdr = QLabel("Stored intelligence")
        themed_style(stored_hdr, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-weight: 700;", t)
        lay.addWidget(stored_hdr)
        checks = [
            ("auto_embed_sources", "Auto-embed sources"),
            ("auto_extract_entities", "Auto-extract entities"),
            ("auto_extract_dates", "Auto-extract dates"),
            ("auto_extract_citations", "Auto-extract citations"),
            ("auto_extract_tables", "Auto-extract tables"),
            ("store_transcripts", "Store transcripts"),
            ("store_embeddings", "Store embeddings"),
            ("pause_background_while_answering", "Pause background jobs while answering"),
            ("boost_research_focus", "Rank research focuses (★) higher in chat"),
        ]
        checks_grid = QGridLayout()
        checks_grid.setSpacing(6)
        self._intelligence_checks.clear()
        for idx, (key, label) in enumerate(checks):
            cb = QCheckBox(label)
            themed_style(cb, lambda t: _label_style(t, muted=False, size=12), t)
            self._intelligence_checks[key] = cb
            checks_grid.addWidget(cb, idx // 2, idx % 2)
        lay.addLayout(checks_grid)

        warn = QLabel("Changing the embedding role marks embedding-dependent artifacts stale for rebuild.")
        warn.setWordWrap(True)
        themed_style(warn, lambda t: _label_style(t, muted=True, size=11), t)
        lay.addWidget(warn)

        save_btn = QPushButton("Save Defaults")
        save_btn.setFixedHeight(32)
        save_btn.setFixedWidth(140)
        themed_style(save_btn, _btn_primary, t)
        save_btn.clicked.connect(self._on_save_defaults)
        lay.addWidget(save_btn, alignment=Qt.AlignmentFlag.AlignRight)
        return w

    def _refresh_defaults_combos(self, installed_models) -> None:
        svc = getattr(self._ctx, "ai_setup_service", None)
        policy_svc = getattr(self._ctx, "processing_policy_service", None)
        catalog = svc.get_active_backend_catalog() if svc and hasattr(svc, "get_active_backend_catalog") else []
        installed_ids = {model.id for model in installed_models}
        catalog_by_id = {m.id: m for m in catalog}

        all_models = list(installed_models)

        role_capability = {
            "embedding_model": "embedding",
            "vision_model": "vision",
        }
        for role, combo in self._role_combos.items():
            required = role_capability.get(role)
            recommendations = getattr(self, '_setup_snapshot', {}).get('role_descriptions', {}).get(role, {}).get('recommendations') or []
            models = [m for m in all_models if not required or required in getattr(m, "tags", [])]
            current = self._current_role_model(role)
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("(fallback)", "")
            added = {""}
            for rec_id in recommendations[:3]:
                info = catalog_by_id.get(rec_id)
                label = info.name if info else rec_id
                suffix = "installed" if rec_id in installed_ids else "download"
                if role == "transcription_model":
                    suffix = "local Whisper"
                combo.addItem(f"Suggested: {label} ({suffix})", rec_id)
                added.add(rec_id)
            for m in models:
                if m.id in added:
                    continue
                combo.addItem(m.name or m.id, m.id)
                added.add(m.id)
            if current and current not in added:
                combo.addItem(f"Custom: {current}", current)
            idx = next((i for i in range(combo.count()) if combo.itemData(i) == current), 0)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)
            desc = getattr(self, '_setup_snapshot', {}).get('role_descriptions', {}).get(role, {})
            guide = desc.get("guide", "")
            tier = desc.get("hardware_tier")
            max_ctx = desc.get("max_context_tokens")
            if tier:
                guide = f"{guide} Hardware tier: {tier}; suggested context ceiling: {max_ctx or 'auto'} tokens."
            if guide and role in self._role_help_labels:
                self._role_help_labels[role].setText(guide)
            self._update_role_download_button(role)

        if policy_svc:
            settings = getattr(self, '_setup_snapshot', {}).get('settings') or {}
            self._set_combo_data(self._processing_mode_combo, settings.get("default_processing_mode", "balanced"))
            self._set_combo_data(self._background_level_combo, settings.get("background_level", "normal"))
            self._set_combo_data(self._auto_transcribe_combo, settings.get("auto_transcribe", "ask"))
            for key, cb in self._intelligence_checks.items():
                cb.blockSignals(True)
                cb.setChecked(bool(settings.get(key, False)))
                cb.blockSignals(False)

    def _set_combo_data(self, combo: Optional[QComboBox], value: str) -> None:
        if not combo:
            return
        idx = next((i for i in range(combo.count()) if combo.itemData(i) == value), 0)
        combo.blockSignals(True)
        combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def _current_role_model(self, role: str) -> str:
        return str(getattr(self, '_setup_snapshot', {}).get('current_roles', {}).get(role) or '')

    def _fallback_save_model_for_role(self, role: str) -> str:
        svc = getattr(self._ctx, "ai_setup_service", None)
        role_svc = getattr(self._ctx, "model_role_service", None)
        if role == "main_answer_model" and svc and hasattr(svc, "get_default_chat_model"):
            default = svc.get_default_chat_model() or ""
            if default:
                return default
        if role == "embedding_model" and svc and hasattr(svc, "get_default_embedding_model"):
            default = svc.get_default_embedding_model() or ""
            if default:
                return default
        if role in {"main_answer_model", "embedding_model", "transcription_model"} and role_svc:
            try:
                recs = role_svc.recommendations_for_role(role)
                return recs[0] if recs else ""
            except Exception:
                return ""
        return ""

    def _on_save_defaults(self) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        selected_roles = {}
        for role, combo in self._role_combos.items():
            model_id = combo.currentData()
            if model_id is None:
                model_id = ""
            if not model_id:
                model_id = self._fallback_save_model_for_role(role)
            selected_roles[role] = model_id
        for role, model_id in selected_roles.items():
            self._bus.ai_setup_action_requested.emit(
                AISetupIntent.SET_MODEL_ROLE,
                AISetupPayload(data={"role": role, "model": model_id}),
            )
        settings = {
            "default_processing_mode": self._processing_mode_combo.currentData() if self._processing_mode_combo else "balanced",
            "background_level": self._background_level_combo.currentData() if self._background_level_combo else "normal",
            "auto_transcribe": self._auto_transcribe_combo.currentData() if self._auto_transcribe_combo else "ask",
        }
        settings.update({key: cb.isChecked() for key, cb in self._intelligence_checks.items()})
        settings["background_processing_enabled"] = settings["background_level"] != "off"
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.SET_INTELLIGENCE_SETTINGS,
            AISetupPayload(data=settings),
        )
        # Refresh models section to show updated saved values
        QTimer.singleShot(200, self, self._refresh_models_section)

    def _on_reset_model_role(self, role: str) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.RESET_MODEL_ROLE,
            AISetupPayload(data={"role": role}),
        )
        QTimer.singleShot(0, self, self._refresh_models_section)

    def _on_download_role_model(self, role: str) -> None:
        from core.events.domains.ai_setup_events import AISetupIntent, AISetupPayload
        combo = self._role_combos.get(role)
        svc = getattr(self._ctx, "ai_setup_service", None)
        if not combo or not svc:
            return
        model_id = combo.currentData() or ""
        backend_id = svc.get_active_backend_id() if hasattr(svc, "get_active_backend_id") else ""
        if not model_id or not backend_id:
            return
        self._role_downloads_by_model.setdefault(model_id, set()).add(role)
        btn = self._role_download_buttons.get(role)
        if btn:
            btn.setVisible(True)
            btn.setEnabled(False)
            btn.setText("0%")
        self._bus.ai_setup_action_requested.emit(
            AISetupIntent.PULL_MODEL,
            AISetupPayload(backend_id=backend_id, model_id=model_id),
        )

    def _update_role_download_button(self, role: str) -> None:
        combo = self._role_combos.get(role)
        btn = self._role_download_buttons.get(role)
        svc = getattr(self._ctx, "ai_setup_service", None)
        if not combo or not btn or not svc:
            return
        model_id = combo.currentData() or ""
        installed = {model.id for model in getattr(self, '_setup_snapshot', {}).get('installed_models') or []}
        catalog_ids = {m.id for m in svc.get_active_backend_catalog()} if hasattr(svc, "get_active_backend_catalog") else set()
        can_download = bool(model_id and model_id in catalog_ids and model_id not in installed)
        if role in self._role_downloads_by_model.get(model_id, set()):
            btn.setVisible(True)
            btn.setEnabled(False)
            if btn.text() == "Download":
                btn.setText("Downloading")
            return
        btn.setText("Download")
        btn.setVisible(can_download)
        btn.setEnabled(can_download)
